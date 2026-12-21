"""Metrics of the breakeven research: plain functions on the tables of stored runs.

The module does no I/O: callers read the result tables, the equity curve and the trades from
a stored run and pass them in. The worker processes of the sweep never import it.

Terms used here, defined for this research only:

- **traded notional** (N): the sum over a run's fills of |quantity| x reference price, plus
  |quantity| x mark price of every position open at the last session. Internal crosses are
  not fills and not part of it.
- **breakeven cost** (BE): the net PnL of a run at zero commission and slippage (G) divided
  by its traded notional, in basis points per unit of notional traded, one way.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

import numpy as np
import numpy.typing as npt

from windtunnel.analysis import EquityCurveRow, TradeRow
from windtunnel.components.commission import IbkrFixed
from windtunnel.kernel import (
    CostKind,
    FateKind,
    Instrument,
    Lifecycle,
    ResultTables,
    Session,
    SplitFactors,
)

BPS = Decimal(10_000)
# The percentiles of the bootstrap: the lower one is the bound of the one-sided test, with
# the upper one it forms the reported interval.
LOWER_QUANTILE = 0.05
UPPER_QUANTILE = 0.95


def month_of(session: Session) -> str:
    """The calendar month of a session, as `YYYY-MM`."""
    return f"{session.year:04d}-{session.month:02d}"


def last_ledger_session(tables: ResultTables) -> Session:
    """The last session of the run's ledger."""
    return max(row.session for row in tables.ledger_cash)


def leg_notional(quantity: int, price: Decimal) -> Decimal:
    """|quantity| x price: the notional of a fill (at its reference price) or of a position
    (at its mark). Every notional of this module comes from here."""
    return abs(quantity) * price


def fill_notional(tables: ResultTables) -> Decimal:
    """Sum over the fills of |quantity| x reference price."""
    return sum((leg_notional(f.quantity, f.reference_price) for f in tables.fills), Decimal(0))


def terminal_notional(tables: ResultTables) -> Decimal:
    """Sum of |quantity| x mark price of the positions held after the last session."""
    last = last_ledger_session(tables)
    return sum(
        (
            leg_notional(p.quantity, p.mark_price)
            for p in tables.ledger_positions
            if p.session == last
        ),
        Decimal(0),
    )


def traded_notional(tables: ResultTables) -> Decimal:
    """N: the notional of the fills plus the notional of the positions open at the end."""
    return fill_notional(tables) + terminal_notional(tables)


@dataclass(frozen=True, slots=True)
class MonthlySeries:
    """G_m and N_m per calendar month, in month order."""

    months: tuple[str, ...]
    g: tuple[Decimal, ...]
    n: tuple[Decimal, ...]


def monthly_series(
    tables: ResultTables, equity: Sequence[EquityCurveRow], initial_capital: Decimal
) -> MonthlySeries:
    """G_m: the change of month-end equity, the first month against the initial capital;
    N_m: the notional of the fills by the month of the fill session, plus the notional of
    the final positions in the last month. Σ G_m is the net PnL, Σ N_m is N."""
    month_end: dict[str, Decimal] = {}
    for row in sorted(equity, key=lambda r: r.session):
        month_end[month_of(row.session)] = row.equity
    months = tuple(month_end)
    g: list[Decimal] = []
    previous = initial_capital
    for month in months:
        g.append(month_end[month] - previous)
        previous = month_end[month]
    n_by_month: defaultdict[str, Decimal] = defaultdict(Decimal)
    for fill in tables.fills:
        n_by_month[month_of(fill.session)] += leg_notional(fill.quantity, fill.reference_price)
    n_by_month[months[-1]] += terminal_notional(tables)
    return MonthlySeries(months, tuple(g), tuple(n_by_month.get(m, Decimal(0)) for m in months))


def commission_cost(
    tables: ResultTables, commission: IbkrFixed, split_factors: SplitFactors
) -> Decimal:
    """C: the commission of every fill of the run under `commission`, at the fill price, in
    point-in-time units (quantity / F, price * F) as Portfolio accounting books it.
    `split_factors` come from the run's snapshot."""
    return sum(
        (
            sum(
                commission.commission_lines(
                    *split_factors.point_in_time(f.instrument, f.session, f.quantity, f.fill_price)
                ).values(),
                Decimal(0),
            )
            for f in tables.fills
        ),
        Decimal(0),
    )


def commission_bps(
    tables: ResultTables, commission: IbkrFixed, split_factors: SplitFactors
) -> Decimal:
    """c_comm: the commission of the run's fills divided by its traded notional, in basis
    points."""
    return commission_cost(tables, commission, split_factors) / traded_notional(tables) * BPS


def breakeven_bps(g: Decimal, n: Decimal) -> Decimal:
    """BE = G / N in basis points: a ratio of sums, not a mean of ratios."""
    return g / n * BPS


def vetoes(tables: ResultTables) -> int:
    """The number of audit records whose fate is `vetoed`; a run with one is invalid."""
    return sum(1 for r in tables.audit_records if r.fate is FateKind.VETOED)


def unsizable_opens(tables: ResultTables) -> tuple[int, int]:
    """The number of opens rejected as unsizable and the number of all opens."""
    opens = [r for r in tables.audit_records if r.lifecycle is Lifecycle.OPEN]
    return sum(1 for r in opens if r.fate is FateKind.REJECTED_UNSIZABLE), len(opens)


# --- bootstrap ------------------------------------------------------------------------


def block_indices(starts: npt.NDArray[np.int64], n: int, block: int) -> npt.NDArray[np.int64]:
    """The month indices of resamples built from blocks of `block` consecutive months
    beginning at `starts` (one row per resample), wrapping around the end, cut to `n`."""
    offsets = np.arange(block)
    wrapped = (starts[:, :, None] + offsets[None, None, :]) % n
    return wrapped.reshape(starts.shape[0], -1)[:, :n]


def circular_block_indices(
    rng: np.random.Generator, n: int, block: int, resamples: int
) -> npt.NDArray[np.int64]:
    """The index matrix of a circular block bootstrap (Politis and Romano 1992): each
    resample joins ceil(n / block) blocks whose starts are uniform on all `n` months."""
    blocks = -(-n // block)
    starts = rng.integers(0, n, size=(resamples, blocks), dtype=np.int64)
    return block_indices(starts, n, block)


def bootstrap_breakeven(
    g: Sequence[Decimal], n: Sequence[Decimal], indices: npt.NDArray[np.int64]
) -> npt.NDArray[np.float64]:
    """BE in basis points of every resample: the same month indices for G and N."""
    g_values = np.array([float(x) for x in g])
    n_values = np.array([float(x) for x in n])
    ratio: npt.NDArray[np.float64] = g_values[indices].sum(axis=1) / n_values[indices].sum(axis=1)
    return ratio * float(BPS)


def lower_bound(samples: npt.NDArray[np.float64]) -> float:
    """The lower percentile: the one-sided lower bound of the test (percentile method)."""
    return float(np.quantile(samples, LOWER_QUANTILE))


def upper_percentile(samples: npt.NDArray[np.float64]) -> float:
    """The upper percentile, the upper end of the reported interval."""
    return float(np.quantile(samples, UPPER_QUANTILE))


def count_above(bounds: Sequence[float], thresholds: Sequence[float]) -> int:
    """The number of lower bounds strictly above their threshold."""
    return sum(1 for b, t in zip(bounds, thresholds, strict=True) if b > t)


# --- the cost check -------------------------------------------------------------------


def fill_keys(tables: ResultTables) -> list[tuple[Session, Instrument, int]]:
    """The fills as sorted (session, instrument, quantity)."""
    return sorted((f.session, f.instrument, f.quantity) for f in tables.fills)


def fills_match(zero: ResultTables, cost: ResultTables) -> bool:
    """Whether two runs have the same fills by session, instrument and quantity."""
    return fill_keys(zero) == fill_keys(cost)


@dataclass(frozen=True, slots=True)
class CostCheck:
    """The comparison of the run with costs against G - c * N.

    `gap` is the net PnL of the run with costs minus `predicted`. It is explained by
    `terminal_slippage` (slippage the prediction charges on the final positions, which no
    fill pays) plus `commission_difference` (C of the run at zero cost minus the commission
    the run with costs booked, which is charged on slipped prices); `residual` is what is
    left and must stay within `residual_bound` (fill prices at 6 decimal places, trade
    values at cents).
    """

    fills_equal: bool
    g: Decimal
    n: Decimal
    n_terminal: Decimal
    c_commission_bps: Decimal
    c_bps: Decimal
    predicted: Decimal
    actual: Decimal
    gap: Decimal
    terminal_slippage: Decimal
    commission_difference: Decimal
    residual: Decimal
    residual_bound: Decimal


def cost_check(
    zero: ResultTables,
    cost: ResultTables,
    g: Decimal,
    cost_net_pnl: Decimal,
    commission: IbkrFixed,
    split_factors: SplitFactors,
    slippage_bps: Decimal,
) -> CostCheck:
    """Compare the run with costs against G - c * N with c = c_comm + c_slip."""
    n = traded_notional(zero)
    n_terminal = terminal_notional(zero)
    c_total = commission_cost(zero, commission, split_factors)
    c_commission_bps = commission_bps(zero, commission, split_factors)
    c_bps = c_commission_bps + slippage_bps
    predicted = g - c_bps / BPS * n
    gap = cost_net_pnl - predicted
    booked = sum(
        (line.amount for line in cost.cost_lines if line.kind is not CostKind.BORROW), Decimal(0)
    )
    terminal_slippage = slippage_bps / BPS * n_terminal
    commission_difference = c_total - booked
    residual = gap - terminal_slippage - commission_difference
    residual_bound = Decimal("0.01") * len(zero.fills) + Decimal("5e-7") * sum(
        (abs(f.quantity) for f in zero.fills), 0
    )
    return CostCheck(
        fills_equal=fills_match(zero, cost),
        g=g,
        n=n,
        n_terminal=n_terminal,
        c_commission_bps=c_commission_bps,
        c_bps=c_bps,
        predicted=predicted,
        actual=cost_net_pnl,
        gap=gap,
        terminal_slippage=terminal_slippage,
        commission_difference=commission_difference,
        residual=residual,
        residual_bound=residual_bound,
    )


@dataclass(frozen=True, slots=True)
class PnlSplit:
    """G split into trading PnL, borrow cost and dividends: G = trading - borrow + dividends."""

    trading: Decimal
    borrow: Decimal
    dividends: Decimal


def pnl_split(tables: ResultTables, g: Decimal) -> PnlSplit:
    """Borrow is the sum of the borrow cost lines, dividends the sum of the dividend lines
    (negative for a short position); trading PnL is what is left of G."""
    borrow = sum((c.amount for c in tables.cost_lines if c.kind is CostKind.BORROW), Decimal(0))
    dividends = sum((d.amount for d in tables.dividend_lines), Decimal(0))
    return PnlSplit(trading=g + borrow - dividends, borrow=borrow, dividends=dividends)


# --- sectors --------------------------------------------------------------------------


def intent_sectors(
    tables: ResultTables, sector_of: Mapping[str, str]
) -> dict[tuple[str, str], str]:
    """The sector of each intent: the one all its legs belong to."""
    sectors: dict[tuple[str, str], set[str]] = defaultdict(set)
    for leg in tables.audit_legs:
        if leg.weight is not None:
            sectors[(leg.strategy_id, leg.intent_id)].add(sector_of[leg.instrument])
    result: dict[tuple[str, str], str] = {}
    for key, found in sectors.items():
        (sector,) = found
        result[key] = sector
    return result


def sector_pnl(
    trades: Iterable[TradeRow], intent_sector: Mapping[tuple[str, str], str]
) -> dict[str, Decimal]:
    """The summed trade PnL per sector."""
    pnl: defaultdict[str, Decimal] = defaultdict(Decimal)
    for trade in trades:
        pnl[intent_sector[(trade.strategy_id, trade.intent_id)]] += trade.pnl
    return dict(pnl)


def sector_notional(tables: ResultTables, sector_of: Mapping[str, str]) -> dict[str, Decimal]:
    """The traded notional of the instruments of each sector: fills at reference price and
    final positions at their mark."""
    notional: defaultdict[str, Decimal] = defaultdict(Decimal)
    last = last_ledger_session(tables)
    for fill in tables.fills:
        if fill.instrument in sector_of:
            notional[sector_of[fill.instrument]] += leg_notional(
                fill.quantity, fill.reference_price
            )
    for position in tables.ledger_positions:
        if position.session == last and position.instrument in sector_of:
            notional[sector_of[position.instrument]] += leg_notional(
                position.quantity, position.mark_price
            )
    return dict(notional)
