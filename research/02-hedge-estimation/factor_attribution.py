# %%
"""How much of the hedge estimation runs' PnL is factor exposure? (post hoc, descriptive)

**Status.** Post hoc and descriptive. The method was fixed after the hedge estimation
runs had been evaluated and before this notebook computed any of its numbers. It runs no
test and gives no interval. It reads the stored runs of `hedge_estimation.py` and runs
nothing new.

**Question.** The strategy removes the market and sector factors from its stocks before it
pairs them, but the traded pair still carries the legs' loadings. How much of a run's
trading PnL comes from that remaining factor exposure, and how much is residual?

**Parts.** Each intent's trading PnL is split per leg and session:

- **Factor PnL**: the position value at the start of an interval times the leg's loadings
  times the factors' simple price returns over that interval. The loadings are those of
  the refit that opened the intent, as its open record holds them.
- **Residual PnL**: the leg's trading PnL minus its factor PnL.
- **Remainder**: what cannot be attributed. It is the trading PnL of a leg and session for
  which a price of the interval is missing, plus the cash that the ledger's rounding of
  each fill to cents adds.

A held position uses the previous close to the close. On a fill session, the quantity
added uses the fill (the open) to the close, and the quantity removed the previous close to
the open; the factors' returns run between the same two times. The factor returns are
price returns, not total returns, because trading PnL leaves out the stocks' dividends.
The three parts add up to the run's **trading PnL**: net PnL plus borrow minus dividends.

**Report.** Per arm, over the grid points:

1. The factor part's share of the variance of monthly trading PnL, cov(factor, total) /
   var(total).
2. The mean of each part in basis points of the traded notional N.
3. The annualised Sharpe ratio of monthly net PnL after costs, of the total and of the
   residual part.
4. Items 1 to 3 for intents with a negative and with a positive hedge ratio.
5. A histogram of the hedge ratios of the baseline's opened intents, with the share of
   negative hedge ratios in research 01's runs with the cointegration filter beside it.
6. Per session, the **net market exposure** and the **net sector exposure** relative to
   the portfolio's gross exposure.
7. Post hoc, section 10: the same split for research 01's runs with the cointegration
   filter, with the residual breakeven of the run configs whose lower bound beat their c.

**Reading rule.** Fixed before any number was seen: the factor part is large if its median
variance share over the baseline's grid points is above `LARGE_SHARE`.

Run it as a script (`python research/02-hedge-estimation/factor_attribution.py`) or cell by
cell in an IDE. Reading the stored runs takes the longest; section 1 prints its time.
"""

# %%
# %matplotlib inline

# %%
from __future__ import annotations

import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pandas as pd
from matplotlib.figure import Figure

from windtunnel.analysis import read_equity_curve, read_performance_metrics
from windtunnel.components.commission import IbkrFixed
from windtunnel.engine import data_view, load_market_data
from windtunnel.engine.mark_price import mark_prices
from windtunnel.kernel import PRICE_QUANTUM, CostKind, Instrument
from windtunnel.persistence import read_run_result, stored_run_dir
from windtunnel.run import resolve_data_root
from windtunnel.snapshot import read_snapshot
from windtunnel.strategy_interface import BarField

# %% [markdown]
# ## 0. Parameters
#
# The cell finds the folder of this notebook and puts it and research 01's folder on the
# path. It sets the parameters:
#
# - `SLIPPAGE_BPS`: the constant one-way slippage in the cost c, the value of the hedge
#   estimation notebook, so that the costs are the same.
# - `HOLD_OUT_START`: the first session of the hold-out. The snapshot is loaded only up to
#   the session before it, and the notebook stops if a run reaches it.
# - `LARGE_SHARE`: the threshold of the reading rule, fixed before any number was seen.
# - `TOLERANCE_USD`: the largest difference allowed between the parts and the trading PnL
#   of a run or month. The attribution marks positions at the closes rounded as the ledger
#   rounds its marks, so only floating-point noise is allowed.
# - `BASELINE`: the arm of the reading rule.
# - `EXPOSURE_QUANTILE`: the upper quantile of a run's daily exposure ratios shown beside
#   their median, to show how high the exposure gets on its worse days without using the
#   single most extreme day.
# - `HEDGE_RATIO_LIMIT`: the half-width of the histogram's x axis. It shows the bulk of
#   the hedge ratios at a readable scale; the share beyond it is printed and noted.
# - `BIN_WIDTH`: the width of the histogram's bins. It divides the axis evenly, so that one
#   bin edge lies exactly at zero.
# - `FILTER_P_VALUE`: the `max_p_value` of research 01's runs with the cointegration
#   filter, whose share of negative hedge ratios is compared with the baseline's.
# - `CHART_FILE`: where the histogram is saved as an image, outside the repository.

# %%
if "__file__" in globals():
    RESEARCH_DIR = Path(__file__).resolve().parent
else:
    _candidates = [Path.cwd(), Path.cwd() / "research" / "02-hedge-estimation"]
    _found = [path for path in _candidates if (path / "hedge_runs.csv").is_file()]
    if not _found:
        raise FileNotFoundError(
            "hedge_runs.csv: not found in " + " or ".join(map(str, _candidates))
        )
    RESEARCH_DIR = _found[0]
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))
if str(RESEARCH_DIR.parent / "01-breakeven-cost") not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR.parent / "01-breakeven-cost"))

# The folders are no packages; they are on the path from the cell above.
import attribution_metrics as am
import breakeven_metrics as bm
import breakeven_sweep as bs
import hedge_metrics as hm
import hedge_sweep as hs

SLIPPAGE_BPS = Decimal(bs.SLIPPAGE_BPS)
HOLD_OUT_START = date(2022, 1, 1)
LARGE_SHARE = 1 / 3
TOLERANCE_USD = 0.01
BASELINE = hs.Arm(*hs.BASELINE)
EXPOSURE_QUANTILE = 0.9
HEDGE_RATIO_LIMIT = 3
BIN_WIDTH = 0.1
FILTER_P_VALUE = "0.05"
CHART_FILE = Path.home() / "claude-reports" / "windtunnel" / "hedge-ratio-histogram.png"
PRICE_DECIMALS = -int(PRICE_QUANTUM.as_tuple().exponent)
print(f"c_slip {SLIPPAGE_BPS} bps one way; hold-out starts {HOLD_OUT_START}")
print(
    "reading rule: the factor part is large if its median variance share is above "
    f"{LARGE_SHARE:.4f}"
)
print(f"tolerance of the sums: {TOLERANCE_USD} USD; baseline {BASELINE.label}")
print(f"exposure quantile: {EXPOSURE_QUANTILE}")
print(f"histogram: x axis +-{HEDGE_RATIO_LIMIT}, bin width {BIN_WIDTH}; chart file {CHART_FILE}")
print(f"cointegration filter of the research 01 runs: max_p_value {FILTER_P_VALUE}")


def require(condition: bool, message: str) -> None:
    """Stop the notebook with `message` unless `condition` holds."""
    if not condition:
        raise RuntimeError(message)


# %% [markdown]
# ## 1. The runs and their parts
#
# The cell loads the snapshot up to the last session before the hold-out and reads every
# run of the index. For each run it splits trading PnL into the three parts, by session and
# by the sign of each intent's hedge ratio. These checks stop the notebook:
#
# 1. a run config ID that differs from the grid, more than one code identity, or a run
#    that reaches the hold-out;
# 2. a filled intent without loadings for a leg in an open record, or whose recorded
#    hedge ratio has another sign than its leg weights;
# 3. a run or month in which the parts differ from trading PnL by more than
#    `TOLERANCE_USD`;
# 4. a run with nonzero commission, which trading PnL would contain but the parts not.
#
# A grid point with a veto in any arm is dropped from every arm, as in the hedge estimation
# notebook. Look at the printed time and the number of valid grid points.

# %%
started = time.monotonic()
base = bs.load_base_config()
index = hs.read_index(hs.INDEX_FILE)
hs.check_index(index, base)
root = resolve_data_root()
(strategy,) = base.strategies
strategy_params: Any = strategy.params
require(base.period_end < HOLD_OUT_START, "the base config reaches the hold-out")
print(f"snapshot ID: {base.snapshot_id}; runs in the index: {len(index)}")

snapshot = read_snapshot(root.snapshot_store, base.snapshot_id)
commission = IbkrFixed(base.commission.params)
split_factors = snapshot.split_factors()
market = load_market_data(snapshot, base.instruments, base.history_start, base.period_end)
view = data_view(market, market.sessions[-1])
require(view.sessions[-1] < HOLD_OUT_START, "the snapshot view reaches the hold-out")
instruments = view.instruments
prices = am.Prices(
    view.sessions,
    {instrument: k for k, instrument in enumerate(instruments)},
    view.bars(BarField.OPEN),
    # The ledger marks at the close rounded to the price scale (`price_from_float`).
    np.round(view.bars(BarField.CLOSE), PRICE_DECIMALS),
)
marks = {instrument: mark.price for instrument, mark in mark_prices(view).items()}
eligible = tuple(Instrument(i) for i in strategy_params["pair_selection"]["eligible"])
MARKET = tuple(Instrument(f) for f in strategy_params["factor_model"]["factors"])
SECTORS = tuple(Instrument(s["sector_factor"]) for s in strategy_params["sectors"])
GROUPS = ("negative", "positive")
print(f"sessions {view.sessions[0]} to {view.sessions[-1]}; market factor {MARKET}")
print(f"{len(SECTORS)} sector factors: {', '.join(SECTORS)}")


@dataclass(frozen=True)
class RunParts:
    """What the notebook keeps of one run: monthly series (months on the last axis), per
    group monthly series (groups x months), and the daily exposure ratios."""

    code_identity: str
    vetoes: int
    last_session: date
    n: float
    c: float
    months: tuple[str, ...]
    g_monthly: npt.NDArray[np.float64]
    n_monthly: npt.NDArray[np.float64]
    trading: npt.NDArray[np.float64]
    net: npt.NDArray[np.float64]
    factor: npt.NDArray[np.float64]
    residual: npt.NDArray[np.float64]
    remainder: npt.NDArray[np.float64]
    rounding: float
    group_factor: npt.NDArray[np.float64]
    group_residual: npt.NDArray[np.float64]
    group_remainder: npt.NDArray[np.float64]
    group_notional: npt.NDArray[np.float64]
    intents: tuple[int, int]
    hedge_ratios: npt.NDArray[np.float64]
    net_market: npt.NDArray[np.float64]
    net_sector: npt.NDArray[np.float64]


def read_parts(
    label: str, run_id: str, run_config_id: str, eligible: tuple[Instrument, ...]
) -> RunParts:
    """Read one stored run and split its trading PnL; `eligible` are the run's eligible
    stocks, which tell the legs of an intent apart."""
    run_dir = stored_run_dir(root.runs_dir, run_id)
    require(run_dir is not None, f"{label}: no stored run {run_id}")
    assert run_dir is not None
    stored = read_run_result(run_dir)
    require(stored.run_config_id == run_config_id, f"{label}: stored run config ID differs")
    tables = stored.tables
    require(
        all(c.kind is CostKind.BORROW or c.amount == 0 for c in tables.cost_lines),
        f"{label}: a commission line",
    )
    g = read_performance_metrics(run_dir).total_net_pnl
    capital = Decimal(str(base.initial_capital.amount))
    series = bm.monthly_series(tables, read_equity_curve(run_dir), capital)
    months = series.months
    borrow = am.lines_by_month(
        [(c.session, c.amount) for c in tables.cost_lines if c.kind is CostKind.BORROW],
        months,
        bm.month_of,
    )
    dividends = am.lines_by_month(
        [(d.session, d.amount) for d in tables.dividend_lines], months, bm.month_of
    )
    trading = np.array(
        [float(gm + b - d) for gm, b, d in zip(series.g, borrow, dividends, strict=True)]
    )
    require(
        abs(trading.sum() - float(bm.pnl_split(tables, g).trading)) <= TOLERANCE_USD,
        f"{label}: monthly trading PnL does not sum to the run's",
    )

    records = hm.opened_intents(tables)
    weights = hm.leg_weights(tables.audit_legs, records, eligible)
    loadings = {}
    hedge_ratios = []
    for record in records:
        require(record.strategy_reference is not None, f"{label}: an open without reference")
        assert record.strategy_reference is not None
        reference = hm.parse_reference(record.strategy_reference)
        loadings[record.intent_id] = reference.loadings
        hedge_ratios.append(reference.hedge_ratio)
        require(
            (reference.hedge_ratio < 0) == weights[record.intent_id].negative_hedge_ratio,
            f"{label}: intent {record.intent_id}: the hedge ratio's sign differs from its legs'",
        )
    group_of = {
        intent: GROUPS[0] if legs.negative_hedge_ratio else GROUPS[1]
        for intent, legs in weights.items()
    }
    result = am.attribute_run(tables, prices, loadings, group_of)

    month_of_row = am.month_index(view.sessions, months, bm.month_of)
    count = len(months)
    rounding = am.monthly(am.cash_rounding(tables, view.sessions), month_of_row, count)

    def by_group(daily: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
        rows = np.zeros((len(GROUPS), count))
        for k, group in enumerate(result.groups):
            rows[GROUPS.index(group)] = am.monthly(daily[:, k], month_of_row, count)
        return rows

    group_factor = by_group(result.factor)
    group_residual = by_group(result.residual)
    group_remainder = by_group(result.remainder)
    factor = group_factor.sum(axis=0)
    residual = group_residual.sum(axis=0)
    remainder = group_remainder.sum(axis=0) + rounding
    differences = factor + residual + remainder - trading
    require(
        np.abs(differences).max() <= TOLERANCE_USD,
        f"{label}: the parts differ from trading PnL by up to {np.abs(differences).max():.4f}",
    )
    require(
        abs(differences.sum()) <= TOLERANCE_USD, f"{label}: the parts do not sum to trading PnL"
    )

    notional_of = am.intent_notional_by_month(tables, marks, months, bm.month_of)
    group_notional = np.zeros((len(GROUPS), count))
    for intent, values in notional_of.items():
        group_notional[GROUPS.index(group_of[intent])] += values
    n = float(bm.traded_notional(tables))
    c = float(bm.commission_bps(tables, commission, split_factors) + SLIPPAGE_BPS) / 1e4
    g_monthly = np.array([float(x) for x in series.g])
    n_monthly = np.array([float(x) for x in series.n])
    net = g_monthly - c * n_monthly
    net_market, net_sector = am.exposure_ratios(result, MARKET, SECTORS)
    code_identity = stored.provenance["code_identity"]
    require(isinstance(code_identity, str), f"{label}: no code identity")
    return RunParts(
        code_identity=str(code_identity),
        vetoes=bm.vetoes(tables),
        last_session=max(bm.last_ledger_session(tables), max(f.session for f in tables.fills)),
        n=n,
        c=c,
        months=months,
        g_monthly=g_monthly,
        n_monthly=n_monthly,
        trading=trading,
        net=net,
        factor=factor,
        residual=residual,
        remainder=remainder,
        rounding=float(rounding.sum()),
        group_factor=group_factor,
        group_residual=group_residual,
        group_remainder=group_remainder,
        group_notional=group_notional,
        intents=(
            sum(1 for g in group_of.values() if g == GROUPS[0]),
            sum(1 for g in group_of.values() if g == GROUPS[1]),
        ),
        hedge_ratios=np.array(hedge_ratios),
        net_market=net_market,
        net_sector=net_sector,
    )


runs: defaultdict[str, dict[hs.Arm, RunParts]] = defaultdict(dict)
for row in index:
    runs[row.point.config_label][row.point.arm] = read_parts(
        row.point.label, row.run_id, row.run_config_id, eligible
    )
    if len(runs[row.point.config_label]) == len(hs.ARMS):
        print(f"{row.point.config_label}: read, {time.monotonic() - started:.0f} s")

checked = [parts for by_arm in runs.values() for parts in by_arm.values()]
require(len(checked) == len(index), "not every run of the index was read")
require(len({p.code_identity for p in checked}) == 1, "the runs have more than one code identity")
require(all(p.last_session < HOLD_OUT_START for p in checked), "a run reaches the hold-out")
invalid = sorted(label for label, by_arm in runs.items() if any(p.vetoes for p in by_arm.values()))
valid = {label: by_arm for label, by_arm in runs.items() if label not in invalid}
labels = sorted(valid)
print(f"grid points with a veto in any arm (dropped from every arm): {len(invalid)} {invalid}")
print(f"valid grid points: {len(valid)}; read in {time.monotonic() - started:.0f} s")
print(f"parts equal trading PnL in every run and month within {TOLERANCE_USD} USD")

# %% [markdown]
# ## 2. Variance share and reading rule
#
# For each run, the variance share of a part is cov(part, trading PnL) / var(trading PnL)
# over its months; the shares of the three parts add up to one. The table shows, per arm,
# the median and the range over the grid points. The last line applies the reading rule to
# the baseline's factor part. Look at the factor column and at that line.


# %%
def shares(parts: RunParts) -> dict[str, float]:
    """The variance shares of the three parts of a run's monthly trading PnL."""
    return {
        name: am.variance_share(getattr(parts, name), parts.trading)
        for name in ("factor", "residual", "remainder")
    }


share_rows = []
share_of: dict[hs.Arm, npt.NDArray[np.float64]] = {}
for arm in hs.ARMS:
    per_point = [shares(valid[label][arm]) for label in labels]
    share_of[arm] = np.array([s["factor"] for s in per_point])
    row_values: dict[str, Any] = {"arm": arm.label}
    for name in ("factor", "residual", "remainder"):
        values = np.array([s[name] for s in per_point])
        row_values[f"{name}_median"] = np.median(values)
        row_values[f"{name}_min"] = values.min()
        row_values[f"{name}_max"] = values.max()
    share_rows.append(row_values)
print(pd.DataFrame(share_rows).round(3).to_string(index=False))
baseline_median = float(np.median(share_of[BASELINE]))
verdict = "large" if baseline_median > LARGE_SHARE else "not large"
print(
    f"reading rule: median factor share over the {len(labels)} baseline grid points "
    f"{baseline_median:.3f} against {LARGE_SHARE:.3f}: the factor part is {verdict}"
)

# %% [markdown]
# ## 3. Chart
#
# The chart shows the factor part's variance share of every grid point, one column per arm.
# The dashed line is the threshold of the reading rule; a short bar marks each arm's median.

# %%
fig = Figure(figsize=(7, 4))
ax = fig.add_subplot()
for k, arm in enumerate(hs.ARMS):
    values = share_of[arm]
    jitter = np.linspace(-0.15, 0.15, len(values))
    ax.scatter(k + jitter, values, s=14, alpha=0.7)
    ax.plot([k - 0.25, k + 0.25], [np.median(values)] * 2, color="black")
ax.axhline(LARGE_SHARE, linestyle="--", color="grey", linewidth=1)
ax.set_xticks(range(len(hs.ARMS)), [arm.label for arm in hs.ARMS])
ax.set_ylabel("factor share of the variance of monthly trading PnL")
ax.set_title(f"Factor share per grid point ({len(labels)} grid points per arm)")
fig  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 4. Means in basis points of N
#
# Per run, each part summed over the period and divided by its traded notional N, a ratio
# of sums. The table shows the median and the mean over the grid points per arm, and the
# remainder's ledger rounding alone. The remainder is the size of what this split cannot
# attribute; look at whether it is small next to the other two parts.

# %%
mean_rows = []
for arm in hs.ARMS:
    by_point = [valid[label][arm] for label in labels]
    row_values = {"arm": arm.label}
    for name in ("trading", "factor", "residual", "remainder"):
        values = np.array([getattr(p, name).sum() / p.n * 1e4 for p in by_point])
        row_values[f"{name}_median"] = np.median(values)
        row_values[f"{name}_mean"] = values.mean()
    row_values["rounding_mean"] = float(np.mean([p.rounding / p.n * 1e4 for p in by_point]))
    row_values["abs_remainder_share"] = float(
        np.median([np.abs(p.remainder).sum() / np.abs(p.trading).sum() for p in by_point])
    )
    mean_rows.append(row_values)
print(pd.DataFrame(mean_rows).round(4).to_string(index=False))
print("abs_remainder_share: median over grid points of sum |remainder_m| / sum |trading_m|")
for arm in hs.ARMS:
    by_point = [valid[label][arm] for label in labels]
    remainder_range = np.array([p.remainder.sum() / p.n * 1e4 for p in by_point])
    largest_share = max(np.abs(p.remainder).sum() / np.abs(p.trading).sum() for p in by_point)
    print(
        f"{arm.label}: remainder {remainder_range.min():.2e} to {remainder_range.max():.2e} bps of "
        f"N; largest sum |remainder_m| / sum |trading_m| {largest_share:.2e}"
    )

# %% [markdown]
# ## 5. Sharpe ratio of the total and of the residual part
#
# The total is the monthly net PnL G_m - c * N_m of the hedge estimation notebook. The
# **residual net** is that minus the factor PnL of the month: residual, remainder, borrow
# and dividends after costs. It shows the result if the factor exposure had been hedged at
# no cost; the cost of such a hedge is not in it. The table shows the median and the mean
# over the grid points, and the number of grid points in which the residual net has the
# higher Sharpe ratio.

# %%
sharpe_rows = []
for arm in hs.ARMS:
    by_point = [valid[label][arm] for label in labels]
    total = np.array([hm.sharpe(p.net) for p in by_point])
    residual_net = np.array([hm.sharpe(p.net - p.factor) for p in by_point])
    sharpe_rows.append(
        {
            "arm": arm.label,
            "total_median": np.median(total),
            "total_mean": total.mean(),
            "residual_net_median": np.median(residual_net),
            "residual_net_mean": residual_net.mean(),
            "residual_higher": int((residual_net > total).sum()),
        }
    )
print(pd.DataFrame(sharpe_rows).round(3).to_string(index=False))

# %% [markdown]
# ## 6. Intents with a negative and a positive hedge ratio
#
# The cell repeats sections 2, 4 and 5 per group; a **negative hedge ratio** puts both legs
# on the same side. The group series are trading PnL, since borrow and dividends belong to
# no intent. The group's cost is c times its notional: its filled market allocations by
# month and its own positions open at the end, without the crosses, which carry no cost.
# Look at whether the factor share differs between the groups.

# %%
group_rows = []
for arm in hs.ARMS:
    by_point = [valid[label][arm] for label in labels]
    for k, group in enumerate(GROUPS):
        share, factor_bps, residual_bps, remainder_bps, total_sr, residual_sr = (
            [] for _ in range(6)
        )
        for p in by_point:
            f, r, m = p.group_factor[k], p.group_residual[k], p.group_remainder[k]
            t = f + r + m
            notional = p.group_notional[k]
            if notional.sum() == 0 or np.var(t) == 0:
                continue
            share.append(am.variance_share(f, t))
            factor_bps.append(f.sum() / notional.sum() * 1e4)
            residual_bps.append(r.sum() / notional.sum() * 1e4)
            remainder_bps.append(m.sum() / notional.sum() * 1e4)
            net = t - p.c * notional
            total_sr.append(hm.sharpe(net))
            residual_sr.append(hm.sharpe(net - f))
        group_rows.append(
            {
                "arm": arm.label,
                "group": group,
                "grid_points": len(share),
                "opened_intents": sum(p.intents[k] for p in by_point),
                "factor_share_median": np.median(share),
                "factor_bps_median": np.median(factor_bps),
                "residual_bps_median": np.median(residual_bps),
                "remainder_bps_median": np.median(remainder_bps),
                "total_sharpe_median": np.median(total_sr),
                "residual_sharpe_median": np.median(residual_sr),
            }
        )
print(pd.DataFrame(group_rows).round(3).to_string(index=False))

# %% [markdown]
# ## 7. Hedge ratios of the opened intents
#
# The cell pools the recorded **hedge ratio** of every opened intent of the baseline over
# the valid grid points. It prints:
#
# 1. the number of intents and grid points, the share with a negative hedge ratio, the
#    share beyond the chart's axis, and quantiles of the hedge ratio;
# 2. the share negative per grid point, because the same pair and refit can recur in
#    several grid points and so weigh more than once in the pooled share.
#
# Look at whether the pooled share matches the baseline's negative share in the hedge
# estimation notebook, and at how far the grid points spread around it.

# %%
ratios = np.concatenate([valid[label][BASELINE].hedge_ratios for label in labels])
negative_share = float((ratios < 0).mean())
outside_share = float((np.abs(ratios) > HEDGE_RATIO_LIMIT).mean())
per_point_negative = np.array(
    [(valid[label][BASELINE].hedge_ratios < 0).mean() for label in labels]
)
QUANTILES = (0.05, 0.25, 0.5, 0.75, 0.95)
print(f"{BASELINE.label}: {len(ratios)} opened intents over {len(labels)} grid points")
print(f"negative: {negative_share:.2%}; beyond +-{HEDGE_RATIO_LIMIT}: {outside_share:.2%}")
print(
    "quantiles: "
    + ", ".join(
        f"{q:.0%} {x:.3f}" for q, x in zip(QUANTILES, np.quantile(ratios, QUANTILES), strict=True)
    )
)
print(
    f"negative per grid point: min {per_point_negative.min():.2%}, "
    f"median {np.median(per_point_negative):.2%}, max {per_point_negative.max():.2%}"
)

# %% [markdown]
# The histogram shows the pooled hedge ratios on bins of `BIN_WIDTH`, one edge at zero.
# The height of a bar is its share of all opened intents, including those beyond the axis,
# which are left out rather than piled into the outer bins. Each side carries its share of
# all intents. The chart is also saved to `CHART_FILE`.

# %%
NEGATIVE_COLOR, POSITIVE_COLOR = "#257de0", "#f47230"
steps = round(HEDGE_RATIO_LIMIT / BIN_WIDTH)
edges = np.arange(-steps, steps + 1) * BIN_WIDTH
counts, _ = np.histogram(ratios, bins=edges)
heights = 100 * counts / len(ratios)
fig = Figure(figsize=(7, 5), layout="constrained")
ax = fig.add_subplot()
ax.bar(
    edges[:-1],
    heights,
    width=BIN_WIDTH,
    align="edge",
    color=np.where(edges[:-1] < 0, NEGATIVE_COLOR, POSITIVE_COLOR),
    edgecolor="white",
    linewidth=0.5,
)
top = heights.max()
for x, color, text, side_share in (
    (-HEDGE_RATIO_LIMIT / 2, NEGATIVE_COLOR, "both legs on\nthe same side", negative_share),
    (HEDGE_RATIO_LIMIT / 2, POSITIVE_COLOR, "legs on\nopposite sides", 1 - negative_share),
):
    ax.text(
        x,
        top * 0.95,
        f"{text}\n{side_share:.0%}",
        color=color,
        fontsize=17,
        ha="center",
        va="top",
        fontweight="bold",
    )
ax.text(
    0.99,
    -0.2,
    f"{outside_share:.1%} of intents lie beyond the axis and are not shown",
    transform=ax.transAxes,
    ha="right",
    va="top",
    fontsize=11,
    color="#666666",
)
ax.axvline(0, color="#191919", linewidth=1)
ax.set_xlim(-HEDGE_RATIO_LIMIT, HEDGE_RATIO_LIMIT)
ax.set_ylim(0, top * 1.05)
ax.set_xlabel("hedge ratio", fontsize=17)
ax.set_ylabel("share of opened intents (%)", fontsize=15)
ax.tick_params(labelsize=15)
ax.spines[["top", "right"]].set_visible(False)
CHART_FILE.parent.mkdir(parents=True, exist_ok=True)
fig.savefig(CHART_FILE, dpi=200)
print(f"chart saved: {CHART_FILE}")
fig  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# The cointegration filter might explain the negative hedge ratios: the hedge estimation
# runs select pairs without it. The cell reads research 01's stored grid runs with a
# `max_p_value` of `FILTER_P_VALUE` and counts the negative hedge ratios of their opened
# intents from the leg weights. Each run's eligible stocks come from its stored run config,
# since research 01's runs predate later changes to the base config. It prints the pooled
# share and its range over the runs.
# Look at whether the filter leaves the share about where the baseline has it.

# %%
filter_rows = [
    r
    for r in bs.read_index(bs.INDEX_FILE)
    if r.role == bs.ROLE_GRID and r.point.max_p_value == FILTER_P_VALUE
]
filter_negative = []
for filter_row in filter_rows:
    run_dir = stored_run_dir(root.runs_dir, filter_row.run_id)
    require(run_dir is not None, f"{filter_row.label}: no stored run {filter_row.run_id}")
    assert run_dir is not None
    stored = read_run_result(run_dir)
    require(
        stored.run_config_id == filter_row.run_config_id,
        f"{filter_row.label}: stored run config ID differs",
    )
    strategy_config: Any = stored.run_config["strategies"]
    selection = strategy_config[0]["strategy"]["params"]["pair_selection"]
    require(selection["max_p_value"] == FILTER_P_VALUE, f"{filter_row.label}: another max_p_value")
    run_eligible = tuple(Instrument(i) for i in selection["eligible"])
    opens = hm.opened_intents(stored.tables)
    filter_negative.append(
        np.array(
            [
                w.negative_hedge_ratio
                for w in hm.leg_weights(stored.tables.audit_legs, opens, run_eligible).values()
            ]
        )
    )
per_run_negative = np.array([x.mean() for x in filter_negative])
print(
    f"research 01, max_p_value {FILTER_P_VALUE}: {len(filter_rows)} runs, "
    f"{sum(len(x) for x in filter_negative)} opened intents"
)
print(f"negative pooled: {np.concatenate(filter_negative).mean():.2%}")
print(
    f"negative per run: min {per_run_negative.min():.2%}, "
    f"median {np.median(per_run_negative):.2%}, max {per_run_negative.max():.2%}"
)

# %% [markdown]
# ## 8. Net market and sector exposure
#
# Per session with a position, the **net market exposure** is |sum of position value x
# market loading| over the portfolio's gross exposure. The **net sector exposure** sums
# |net exposure to each sector factor| over the sector factors, divided by the gross
# exposure, so that sectors do not offset each other. Position values use the session's
# marks; the loadings are those of each intent's open record. The table shows, per arm, the
# median over the grid points of each run's median and `EXPOSURE_QUANTILE` quantile over
# its sessions.

# %%
exposure_rows = []
for arm in hs.ARMS:
    by_point = [valid[label][arm] for label in labels]
    exposure_rows.append(
        {
            "arm": arm.label,
            "market_median": np.median([np.median(p.net_market) for p in by_point]),
            "market_upper": np.median(
                [np.quantile(p.net_market, EXPOSURE_QUANTILE) for p in by_point]
            ),
            "sector_median": np.median([np.median(p.net_sector) for p in by_point]),
            "sector_upper": np.median(
                [np.quantile(p.net_sector, EXPOSURE_QUANTILE) for p in by_point]
            ),
        }
    )
print(pd.DataFrame(exposure_rows).round(4).to_string(index=False))

# %% [markdown]
# ## 9. Caveats
#
# - Post hoc and descriptive: no test, no interval. The split was chosen after the hedge
#   estimation results were known.
# - The loadings were fitted on log returns of total-return indices; the split applies them
#   to simple price returns. What that mismatch moves lands in the residual part.
# - The loadings are those of the refit that opened the intent, held for the intent's
#   life; the factor model's later refits do not change them.
# - The universe is survivorship-biased: the findings compare arms on the same universe and
#   are no performance claims.

# %% [markdown]
# ## 10. Research 01's survivors (post hoc)
#
# **Post hoc.** All of research 01's **survivors**, the run configs whose lower bound of BE is
# above their own cost c, use the cointegration filter, which sections 1 to 9 do not split.
# This section splits research 01's grid runs with a `max_p_value` of `FILTER_P_VALUE` in the
# same way. The survivors were selected on the same data that this section splits, so their
# figures are no out-of-sample evidence.
#
# **Reading rule**, posted before any split was computed
# (https://github.com/alphachain-trading/windtunnel/issues/418#issuecomment-8030576996): a
# survivor holds if the lower bound of its **residual breakeven**, (G - factor PnL) / N, is
# above its own c. Borrow and dividends stay in. It assumes a perfect factor hedge at no
# cost, so it is optimistic.

# %% [markdown]
# The cell reads the runs with `read_parts` and its checks, with each run's eligible stocks
# from its stored run config. It stops on a veto, a second code identity, a session in the
# hold-out or runs that cover different months, and unless its BE, lower bound and c match
# research 01's. It sets:
#
# - `R01_BLOCK`, `R01_RESAMPLES`, `R01_SEED`: research 01's bootstrap, copied from
#   `research/01-breakeven-cost/breakeven_cost.py` because importing that notebook would run
#   it. The quantiles come from its module `breakeven_metrics`.
# - `R01_RUNS`: the number of research 01 grid runs with the filter.
# - `R01_SURVIVORS`: BE, lower bound and c of research 01's survivors, in basis points, as
#   its notebook prints them at the tag `research-01`; `R01_DECIMALS` is their precision.
# - `SURVIVOR_CHART_FILE`: where the chart is saved, outside the repository.

# %%
R01_BLOCK = 3
R01_RESAMPLES = 10_000
R01_SEED = 0
R01_RUNS = 36
R01_SURVIVORS = {
    "f252-ols-ewm-z1.5-p0.05": (21.37, 7.73, 4.92),
    "f504-ols-rolling-z1-p0.05": (17.11, 6.02, 4.88),
    "f504-ols-ewm-z1-p0.05": (16.39, 5.02, 4.86),
}
R01_DECIMALS = 2
SURVIVOR_CHART_FILE = (
    Path.home() / "claude-reports" / "windtunnel" / "research-01-survivors-residual-breakeven.png"
)
print(
    f"research 01 bootstrap: block {R01_BLOCK} months, {R01_RESAMPLES} resamples, "
    f"seed {R01_SEED}, quantiles {bm.LOWER_QUANTILE} and {bm.UPPER_QUANTILE}"
)

filtered: dict[str, RunParts] = {}
for filter_row in filter_rows:
    run_dir = stored_run_dir(root.runs_dir, filter_row.run_id)
    require(run_dir is not None, f"{filter_row.label}: no stored run {filter_row.run_id}")
    assert run_dir is not None
    run_config: Any = read_run_result(run_dir).run_config
    require(
        set(run_config["instruments"]) <= set(instruments),
        f"{filter_row.label}: an instrument outside the snapshot view",
    )
    require(
        view.sessions[0] <= date.fromisoformat(run_config["period_start"])
        and date.fromisoformat(run_config["period_end"]) <= view.sessions[-1],
        f"{filter_row.label}: a period outside the snapshot view",
    )
    require(
        Decimal(run_config["initial_capital"]["amount"]) == base.initial_capital.amount,
        f"{filter_row.label}: another initial capital",
    )
    selection = run_config["strategies"][0]["strategy"]["params"]["pair_selection"]
    require(selection["max_p_value"] == FILTER_P_VALUE, f"{filter_row.label}: another max_p_value")
    filtered[filter_row.label] = read_parts(
        filter_row.label,
        filter_row.run_id,
        filter_row.run_config_id,
        tuple(Instrument(i) for i in selection["eligible"]),
    )
filtered_parts = list(filtered.values())
require(len(filtered) == R01_RUNS, f"{len(filtered)} research 01 runs, not {R01_RUNS}")
require(all(p.vetoes == 0 for p in filtered_parts), "a research 01 run has a veto")
require(
    len({p.code_identity for p in filtered_parts}) == 1,
    "the research 01 runs have more than one code identity",
)
require(
    all(p.last_session < HOLD_OUT_START for p in filtered_parts),
    "a research 01 run reaches the hold-out",
)
require(len({p.months for p in filtered_parts}) == 1, "the research 01 runs cover different months")
require(
    all(abs(p.n_monthly.sum() - p.n) <= TOLERANCE_USD for p in filtered_parts),
    "a research 01 run's monthly N does not sum to its N",
)
r01_months = filtered_parts[0].months
r01_indices = bm.circular_block_indices(
    np.random.default_rng(R01_SEED), len(r01_months), R01_BLOCK, R01_RESAMPLES
)
print(
    f"research 01 runs read: {len(filtered)}, {len(r01_months)} months each "
    f"({r01_months[0]} to {r01_months[-1]}), no veto"
)
print(f"parts equal trading PnL in every run and month within {TOLERANCE_USD} USD")


def resampled_breakeven(
    g_monthly: npt.NDArray[np.float64],
    n_monthly: npt.NDArray[np.float64],
    indices: npt.NDArray[np.int64],
) -> npt.NDArray[np.float64]:
    """BE in basis points of every resample: the ratio of the resampled sums, as research
    01's `bootstrap_breakeven` computes it, on float series."""
    g_sums = g_monthly[indices].sum(axis=1)
    n_sums = n_monthly[indices].sum(axis=1)
    ratio: npt.NDArray[np.float64] = g_sums / n_sums * 1e4
    return ratio


run_records = []
for label, p in filtered.items():
    total_samples = resampled_breakeven(p.g_monthly, p.n_monthly, r01_indices)
    residual_samples = resampled_breakeven(p.g_monthly - p.factor, p.n_monthly, r01_indices)
    run_records.append(
        {
            "label": label,
            "opened_intents": sum(p.intents),
            "BE": p.g_monthly.sum() / p.n * 1e4,
            "BE_low": bm.lower_bound(total_samples),
            "BE_high": bm.upper_percentile(total_samples),
            "factor_bps": p.factor.sum() / p.n * 1e4,
            "residual_BE": (p.g_monthly - p.factor).sum() / p.n * 1e4,
            "residual_low": bm.lower_bound(residual_samples),
            "residual_high": bm.upper_percentile(residual_samples),
            "c": p.c * 1e4,
            "factor_share": am.variance_share(p.factor, p.trading),
            "sharpe_net": float(hm.sharpe(p.net)),
            "sharpe_residual_net": float(hm.sharpe(p.net - p.factor)),
        }
    )
filtered_table = pd.DataFrame(run_records).set_index("label")
survivors = filtered_table[filtered_table["BE_low"] > filtered_table["c"]].sort_values(
    "BE_low", ascending=False
)
require(
    set(survivors.index) == set(R01_SURVIVORS),
    f"survivors {sorted(survivors.index)}, research 01 found {sorted(R01_SURVIVORS)}",
)
for survivor_label, printed in R01_SURVIVORS.items():
    reproduced = survivors.loc[survivor_label, ["BE", "BE_low", "c"]].round(R01_DECIMALS)
    require(
        tuple(reproduced) == printed,
        f"{survivor_label}: BE, lower bound and c {tuple(reproduced)}, research 01 {printed}",
    )
print(f"survivors, BE, lower bounds and c match research 01 to {R01_DECIMALS} decimals")

# %% [markdown]
# The table shows the survivors, the runs whose lower bound of BE is above c, as research 01
# found them. Values are in basis points of N, except the opened intents, the factor share
# of the variance of monthly trading PnL, and the annualised Sharpe ratios of monthly net
# PnL after costs: total, and with the factor part removed (the residual net of section 5).
# The line below gives the medians over all `R01_RUNS` runs. Look at the residual lower bound
# against c.

# %%
print(survivors.round(3).to_string())
print(
    f"median over the {len(filtered_table)} runs: "
    + ", ".join(f"{name} {value:.3f}" for name, value in filtered_table.median().items())
)
residual_above = filtered_table[filtered_table["residual_low"] > filtered_table["c"]]
print(
    f"runs with residual lower bound above their c: {len(residual_above)} of "
    f"{len(filtered_table)} {list(residual_above.index)}"
)
for survivor_label, residual_low, c_bps in zip(
    survivors.index, survivors["residual_low"], survivors["c"], strict=True
):
    rule_verdict = "holds" if residual_low > c_bps else "does not hold"
    print(
        f"reading rule, {survivor_label}: residual lower bound {residual_low:.3f} against "
        f"c {c_bps:.3f}: {rule_verdict}"
    )

# %% [markdown]
# The chart shows, per survivor, BE and the residual breakeven with their lower to upper
# percentile interval, and c as a marker. A survivor holds by the reading rule if the lower
# end of its residual interval lies above its marker. The chart is also saved to
# `SURVIVOR_CHART_FILE`.

# %%
TOTAL_COLOR, RESIDUAL_COLOR, COST_COLOR = "#257de0", "#f47230", "#191919"
fig = Figure(figsize=(7, 4.5), layout="constrained")
ax = fig.add_subplot()
positions = np.arange(len(survivors))
for offset, column, low, high, color, name in (
    (-0.12, "BE", "BE_low", "BE_high", TOTAL_COLOR, "breakeven"),
    (0.12, "residual_BE", "residual_low", "residual_high", RESIDUAL_COLOR, "residual breakeven"),
):
    ax.errorbar(
        positions + offset,
        survivors[column],
        yerr=[survivors[column] - survivors[low], survivors[high] - survivors[column]],
        fmt="o",
        color=color,
        capsize=4,
        label=f"{name} ({bm.LOWER_QUANTILE:.0%} to {bm.UPPER_QUANTILE:.0%})",
    )
ax.scatter(positions, survivors["c"], marker="_", s=400, color=COST_COLOR, label="c", zorder=3)
ax.axhline(0, color="#999999", linewidth=0.8)
ax.set_xticks(positions, list(survivors.index))
ax.set_ylabel("basis points of N")
ax.set_title("Research 01 survivors: breakeven before and after the factor part (post hoc)")
ax.legend(frameon=False, fontsize=9)
ax.spines[["top", "right"]].set_visible(False)
SURVIVOR_CHART_FILE.parent.mkdir(parents=True, exist_ok=True)
fig.savefig(SURVIVOR_CHART_FILE, dpi=200)
print(f"chart saved: {SURVIVOR_CHART_FILE}")
fig  # noqa: B018  # the cell's output in Jupyter
