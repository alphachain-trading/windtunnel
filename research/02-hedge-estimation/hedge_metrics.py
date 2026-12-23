"""Metrics of the hedge estimation research: plain functions on the tables of stored runs.

The module does no I/O: callers read the result tables, the traces and the snapshot and
pass them in. The worker processes of the sweep never import it. Research 01's metrics
module (`breakeven_metrics`) provides the monthly series, the traded notional N, the
commission and the circular block bootstrap; this module adds what the hedge estimation
research needs beyond them:

- the annualised Sharpe ratio of monthly net PnL G_m - c * N_m and its paired bootstrap
  contrast against the baseline arm;
- the hedge ratio groups of the opened intents, from their recorded leg weights, and the
  traded notional of an intent;
- the residual correlation rho of a pair's legs in the hedge window of its refit,
  rebuilt from the snapshot and the constants and loadings that the `open` record holds,
  with the check that the same levels give the recorded hedge ratio;
- the comparison of the Engle-Granger tests of the four arms.

A **grid point** is one of the parameter combinations of the grid; it runs as one run
config per arm.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Final

import numpy as np
import numpy.typing as npt

from windtunnel.components.strategy.features import (
    FitOn,
    HedgeKind,
    fit_hedge,
    log_returns,
    residual_returns,
    total_return_index,
)
from windtunnel.kernel import (
    AllocationKind,
    AllocationOutcome,
    AuditLegRow,
    AuditRecordRow,
    FateKind,
    Instrument,
    Lifecycle,
    ResultTables,
    Session,
)
from windtunnel.strategy_interface import DataView

MONTHS_PER_YEAR: Final = 12
# Three contrasts at a joint 5 % level (Bonferroni), two-sided percentile intervals.
FAMILY_ALPHA: Final = 0.05
CONTRASTS: Final = 3
LOWER_QUANTILE: Final = FAMILY_ALPHA / CONTRASTS / 2
UPPER_QUANTILE: Final = 1 - LOWER_QUANTILE
# The share of gross notional below which the smaller leg counts as close to a
# single-stock position, and the edges of the rho buckets.
SMALL_LEG_SHARE: Final = 0.2
RHO_EDGES: Final = (0.0, 0.2, 0.4)
RHO_BUCKETS: Final = ("below 0", "0 to 0.2", "0.2 to 0.4", "above 0.4")


# --- Sharpe ratio and its paired bootstrap --------------------------------------------


def net_monthly(
    g: Sequence[Decimal], n: Sequence[Decimal], c_bps: Decimal
) -> npt.NDArray[np.float64]:
    """Monthly net PnL G_m - c * N_m, with c in basis points."""
    c = c_bps / Decimal(10_000)
    return np.array([float(gm - c * nm) for gm, nm in zip(g, n, strict=True)])


def sharpe(values: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    """The annualised Sharpe ratio of monthly values along the last axis: mean / sample
    standard deviation (ddof 1) x sqrt(12)."""
    result: npt.NDArray[np.float64] = (
        values.mean(axis=-1) / values.std(axis=-1, ddof=1) * math.sqrt(MONTHS_PER_YEAR)
    )
    return result


def bootstrap_sharpe(
    net: npt.NDArray[np.float64], indices: npt.NDArray[np.int64]
) -> npt.NDArray[np.float64]:
    """The Sharpe ratio of every resample (rows of `indices`, month indices) of one run's
    monthly net PnL `net`."""
    return sharpe(net[indices])


@dataclass(frozen=True, slots=True)
class Contrast:
    """The mean over grid points of a paired difference, arm minus baseline, with the
    bootstrap percentiles of that mean."""

    estimate: float
    lower: float
    upper: float
    per_grid_point: tuple[float, ...]
    samples: npt.NDArray[np.float64]


def contrast(
    arm: Sequence[npt.NDArray[np.float64]],
    baseline: Sequence[npt.NDArray[np.float64]],
    statistic: Any,
    indices: npt.NDArray[np.int64],
) -> Contrast:
    """The mean over grid points of statistic(arm) - statistic(baseline), grid point by
    grid point, on the sample and on every resample of `indices` (the same months for every
    grid point and both arms, so the dependence between grid points is kept). `statistic`
    maps the months (last axis) of one grid point's series to a number; `arm` and
    `baseline` hold one series (an array with months on its last axis) per grid point, in
    the same order. The interval is at `LOWER_QUANTILE` and `UPPER_QUANTILE`."""
    if len(arm) != len(baseline) or not arm:
        raise ValueError("arm and baseline need the same, nonzero number of grid points")
    per_grid_point = [
        float(statistic(a) - statistic(b)) for a, b in zip(arm, baseline, strict=True)
    ]
    samples = np.mean(
        [
            statistic(a[..., indices]) - statistic(b[..., indices])
            for a, b in zip(arm, baseline, strict=True)
        ],
        axis=0,
    )
    return Contrast(
        estimate=float(np.mean(per_grid_point)),
        lower=float(np.quantile(samples, LOWER_QUANTILE)),
        upper=float(np.quantile(samples, UPPER_QUANTILE)),
        per_grid_point=tuple(per_grid_point),
        samples=samples,
    )


def breakeven_statistic(series: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    """BE in basis points of a (2, months) array of G_m (row 0) and N_m (row 1), or of its
    resamples (2, resamples, months): a ratio of sums, as research 01."""
    result: npt.NDArray[np.float64] = series[0].sum(axis=-1) / series[1].sum(axis=-1) * 1e4
    return result


def reading(item: Contrast) -> str:
    """The reading of a contrast's interval."""
    if item.lower > 0:
        return "better than the baseline"
    if item.upper < 0:
        return "worse than the baseline"
    return "no difference detected"


# --- opened intents, hedge ratio groups, traded notional --------------------------------


def opened_intents(tables: ResultTables) -> list[AuditRecordRow]:
    """The `open` records that opened an intent: fate passed or scaled (not vetoed, not
    rejected as unsizable)."""
    return [
        r
        for r in tables.audit_records
        if r.lifecycle is Lifecycle.OPEN and r.fate in (FateKind.PASSED, FateKind.SCALED)
    ]


@dataclass(frozen=True, slots=True)
class LegWeights:
    """The recorded weights of an opened intent's two legs: first leg, second leg (the
    order of the pair, first listed earlier in `eligible`)."""

    first: Instrument
    second: Instrument
    w_first: float
    w_second: float

    @property
    def negative_hedge_ratio(self) -> bool:
        """Both legs on the same side: the hedge ratio is negative."""
        return self.w_first * self.w_second > 0

    @property
    def small_leg_share(self) -> float:
        """The smaller leg's share of the gross weight |w1| + |w2|."""
        a, b = abs(self.w_first), abs(self.w_second)
        return min(a, b) / (a + b)

    @property
    def near_single_stock(self) -> bool:
        """The smaller leg is below `SMALL_LEG_SHARE` of the gross notional."""
        return self.small_leg_share < SMALL_LEG_SHARE


def leg_weights(
    legs: Iterable[AuditLegRow], opens: Iterable[AuditRecordRow], eligible: Sequence[Instrument]
) -> dict[str, LegWeights]:
    """The leg weights of each opened intent, by intent ID, from the legs of its `open`
    record (the weighted legs of the record's session). Fails unless every open has
    exactly two weighted legs."""
    sessions = {r.intent_id: r.session for r in opens}
    order = {instrument: k for k, instrument in enumerate(eligible)}
    found: defaultdict[str, list[AuditLegRow]] = defaultdict(list)
    for leg in legs:
        if leg.weight is not None and sessions.get(leg.intent_id) == leg.session:
            found[leg.intent_id].append(leg)
    result: dict[str, LegWeights] = {}
    for intent_id in sessions:
        rows = sorted(found[intent_id], key=lambda leg: order[leg.instrument])
        if len(rows) != 2:
            raise ValueError(f"intent {intent_id}: {len(rows)} weighted legs at its open")
        first, second = rows
        assert first.weight is not None and second.weight is not None
        result[intent_id] = LegWeights(
            first.instrument, second.instrument, first.weight, second.weight
        )
    return result


def intent_notional(
    tables: ResultTables, marks: Mapping[Instrument, Decimal]
) -> tuple[dict[str, Decimal], Decimal]:
    """The traded notional of each intent: |quantity| x price over all its filled
    allocations, market and crossed, plus |quantity| x mark of its position still open
    after the last session; and the market part alone, summed over all intents.

    `marks` are the mark prices of the last session (`mark_prices`, as Run marks the
    ledger): an intent can hold a position in an instrument that the ledger has netted to
    zero, so the ledger's marks do not cover every intent. An intent without a filled
    allocation (its orders expired after the period end) has none.

    The market part equals the fills' part of N (a fill is the netted market order of its
    allocations, all at the fill price). The intents' notionals exceed N by the crosses,
    and their open positions by those that net within an instrument."""
    notional: defaultdict[str, Decimal] = defaultdict(Decimal)
    position: defaultdict[tuple[str, Instrument], int] = defaultdict(int)
    market = Decimal(0)
    for a in tables.allocations:
        if a.outcome is not AllocationOutcome.FILLED:
            continue
        assert a.price is not None
        value = abs(a.quantity) * a.price
        notional[a.intent_id] += value
        position[(a.intent_id, a.instrument)] += a.quantity
        if a.kind is AllocationKind.MARKET:
            market += value
    for (intent_id, instrument), quantity in position.items():
        if quantity != 0:
            notional[intent_id] += abs(quantity) * marks[instrument]
    return dict(notional), market


def bucket_of(rho: float) -> str:
    """The fixed rho bucket: below 0, 0 to 0.2, 0.2 to 0.4, above 0.4 (each bucket
    closed at its lower edge)."""
    for edge, name in zip(RHO_EDGES, RHO_BUCKETS, strict=False):
        if rho < edge:
            return name
    return RHO_BUCKETS[-1]


@dataclass(frozen=True, slots=True)
class GroupTotals:
    """The intents of a group, their summed trade PnL and traded notional."""

    intents: int
    pnl: Decimal
    notional: Decimal

    @property
    def pnl_per_notional_bps(self) -> float:
        """Trade PnL per traded notional in basis points (nan without notional)."""
        if self.notional == 0:
            return math.nan
        return float(self.pnl / self.notional * 10_000)


def group_totals(
    group_of: Mapping[str, str],
    pnl: Mapping[str, Decimal],
    notional: Mapping[str, Decimal],
) -> dict[str, GroupTotals]:
    """The totals per group of the intents in `group_of` (intent ID to group)."""
    count: defaultdict[str, int] = defaultdict(int)
    pnl_sum: defaultdict[str, Decimal] = defaultdict(Decimal)
    notional_sum: defaultdict[str, Decimal] = defaultdict(Decimal)
    for intent_id, group in group_of.items():
        count[group] += 1
        pnl_sum[group] += pnl[intent_id]
        notional_sum[group] += notional[intent_id]
    return {g: GroupTotals(count[g], pnl_sum[g], notional_sum[g]) for g in count}


# --- residual correlation rho, rebuilt from the snapshot -------------------------------


@dataclass(frozen=True, slots=True)
class OpenReference:
    """What the `open` record's strategy reference holds of its refit: the refit session,
    the hedge ratio, and per leg its constant and loadings by factor."""

    refit_session: Session
    hedge_ratio: float
    constants: Mapping[Instrument, float]
    loadings: Mapping[Instrument, Mapping[Instrument, float]]


def parse_reference(text: str) -> OpenReference:
    """Parse the strategy reference of an `open` record of ResidualPairsTrading."""
    data = json.loads(text)
    legs = data["legs"]
    return OpenReference(
        refit_session=Session(date.fromisoformat(data["refit_session"])),
        hedge_ratio=float(data["hedge_ratio"]),
        constants={Instrument(k): float(v["constant"]) for k, v in legs.items()},
        loadings={
            Instrument(k): {Instrument(f): float(x) for f, x in v["loadings"].items()}
            for k, v in legs.items()
        },
    )


@dataclass(frozen=True, slots=True)
class PairLevels:
    """A pair's cumulative residual returns over the factor window of a refit, on the
    sessions valid for the pair (row 0 is 0), and which rows lie in the hedge window."""

    levels: npt.NDArray[np.float64]
    in_hedge_window: npt.NDArray[np.bool_]

    def hedge_returns(self) -> npt.NDArray[np.float64]:
        """The residual returns of the hedge window: the changes between its consecutive
        valid levels, as the hedge fit on "returns" uses them."""
        returns: npt.NDArray[np.float64] = np.diff(self.levels[self.in_hedge_window], axis=0)
        return returns


def masked_index(
    view: DataView,
    instruments: Sequence[Instrument],
    first_sessions: Mapping[Instrument, Session],
    last_sessions: Mapping[Instrument, Session],
) -> npt.NDArray[np.float64]:
    """The total-return index of `instruments` over all sessions of `view`, NaN outside
    the eligibility windows set in the strategy's parameters, as ResidualPairsTrading
    masks it: the index is computed first, then masked, so it keeps its base and dividends
    before a window's first session. Before an instrument's first bar the index is NaN
    already."""
    index = total_return_index(view, instruments)
    dates = np.array(view.sessions, dtype="datetime64[D]")
    for column, instrument in enumerate(instruments):
        if instrument in first_sessions:
            index[dates < np.datetime64(first_sessions[instrument]), column] = np.nan
        if instrument in last_sessions:
            index[dates > np.datetime64(last_sessions[instrument]), column] = np.nan
    return index


def factors_by_instrument(strategy_params: Mapping[str, Any]) -> dict[Instrument, list[Instrument]]:
    """The regressors of each eligible instrument in the order of the factor fit: the
    common factors, then its sector factor (none without sectors)."""
    common = [Instrument(f) for f in strategy_params["factor_model"]["factors"]]
    eligible = [Instrument(i) for i in strategy_params["pair_selection"]["eligible"]]
    sectors = strategy_params["sectors"]
    if not sectors:
        return {i: list(common) for i in eligible}
    result: dict[Instrument, list[Instrument]] = {}
    for sector in sectors:
        for instrument in sector["instruments"]:
            result[Instrument(instrument)] = [*common, Instrument(sector["sector_factor"])]
    return {i: result[i] for i in eligible}


class ResidualWindows:
    """Rebuilds a pair's levels at a refit as ResidualPairsTrading computed them.

    `index` is the total-return index of the strategy's instruments (columns, in
    `instruments` order) over `sessions`, NaN outside each eligible instrument's
    eligibility window, as the strategy masks it. `factors_of` gives the regressors of an
    eligible instrument (the common factors, then its sector factor) in the order of the
    factor fit. `formation` is the factor model's lookback; the factor window is the last
    `formation` + 1 sessions up to the refit session, and the hedge window its last
    `hedge_sessions` sessions.
    """

    def __init__(
        self,
        sessions: Sequence[Session],
        instruments: Sequence[Instrument],
        index: npt.NDArray[np.float64],
        factors_of: Mapping[Instrument, Sequence[Instrument]],
        formation: int,
        hedge_sessions: int,
    ) -> None:
        self._row = {s: k for k, s in enumerate(sessions)}
        self._column = {instrument: k for k, instrument in enumerate(instruments)}
        self._index = index
        self._factors_of = factors_of
        self._formation = formation
        self._hedge_sessions = hedge_sessions

    def levels(self, first: Instrument, second: Instrument, reference: OpenReference) -> PairLevels:
        """The pair's levels at the refit of `reference`, under its constants and loadings."""
        factors = list(self._factors_of[first])
        if list(self._factors_of[second]) != factors:
            raise ValueError(f"{first} and {second} have different factors")
        end = self._row[reference.refit_session] + 1
        window = self._formation + 1
        if end < window:
            raise ValueError(f"{reference.refit_session}: the factor window is not full")
        columns = [self._column[i] for i in (first, second, *factors)]
        block = self._index[end - window : end][:, columns]
        valid = np.asarray((block > 0).all(axis=1), dtype=np.bool_)
        rows = np.flatnonzero(valid)
        returns, _ = log_returns(block, valid)
        legs = (first, second)
        residual_return_rows = residual_returns(
            returns[:, :2],
            returns[:, 2:],
            np.array([reference.constants[leg] for leg in legs]),
            np.array([[reference.loadings[leg][f] for f in factors] for leg in legs]),
        )
        levels = np.vstack([np.zeros((1, 2)), np.cumsum(residual_return_rows, axis=0)])
        return PairLevels(levels, rows >= window - self._hedge_sessions)


def residual_correlation(levels: PairLevels) -> float:
    """rho: the correlation of the two legs' residual returns in the hedge window."""
    returns = levels.hedge_returns()
    return float(np.corrcoef(returns[:, 0], returns[:, 1])[0, 1])


def reproduced_hedge_ratio(
    levels: PairLevels, kind: str, fit_on: str, min_observations: int
) -> float | None:
    """The hedge ratio that the run's estimator gives on the rebuilt levels (None if the
    estimator rejects them)."""
    fit = fit_hedge(
        levels.levels, levels.in_hedge_window, HedgeKind(kind), FitOn(fit_on), min_observations
    )
    return None if fit is None else fit.hedge_ratio


def relative_error(found: float, recorded: float) -> float:
    """|found - recorded| / max(|recorded|, 1e-12)."""
    return abs(found - recorded) / max(abs(recorded), 1e-12)


# --- the Engle-Granger tests of the four arms -------------------------------------------

TestKey = tuple[str, str, str]
TestValues = tuple[int | None, float | None, float | None]


def engle_granger_tests(records: Iterable[Mapping[str, Any]]) -> dict[TestKey, TestValues]:
    """The test of each (fit ID, first leg, second leg) of the `cointegration` records:
    observations, statistic and p-value. The field `selected` is left out: it is False
    for a selected pair whose hedge estimation was rejected, which differs between
    estimators."""
    result: dict[TestKey, TestValues] = {}
    for r in records:
        if r["fit_id"] is None:
            continue
        key = (str(r["fit_id"]), str(r["first_leg"]), str(r["second_leg"]))
        result[key] = (r["observations"], r["statistic"], r["p_value"])
    return result


def differing_tests(
    baseline: Mapping[TestKey, TestValues], other: Mapping[TestKey, TestValues]
) -> list[TestKey]:
    """The keys whose test differs between two arms, or that only one arm has."""
    keys = set(baseline) | set(other)
    return sorted(k for k in keys if baseline.get(k) != other.get(k))


def selected_with_rejected_hedge(cointegration: Iterable[Mapping[str, Any]]) -> int:
    """The tested pairs whose `selected` is False. At `max_p_value` 1.0 and `max_pairs` 45
    (C(10, 2), every pair of a sector) the selection takes every pair with a test, so these
    are the selected pairs whose hedge estimation the run's estimator rejected."""
    return sum(
        1
        for r in cointegration
        if r["fit_id"] is not None and r["p_value"] is not None and not r["selected"]
    )
