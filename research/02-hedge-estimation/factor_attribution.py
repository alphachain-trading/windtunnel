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
- **Residual PnL**: the leg's price PnL minus its factor PnL.
- **Remainder**: what cannot be attributed. It is the price PnL of a leg and session for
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
5. Per session, the **net market exposure** and the **net sector exposure** relative to
   the portfolio's gross exposure.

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
PRICE_DECIMALS = -int(PRICE_QUANTUM.as_tuple().exponent)
print(f"c_slip {SLIPPAGE_BPS} bps one way; hold-out starts {HOLD_OUT_START}")
print(
    "reading rule: the factor part is large if its median variance share is above "
    f"{LARGE_SHARE:.4f}"
)
print(f"tolerance of the sums: {TOLERANCE_USD} USD; baseline {BASELINE.label}")
print(f"exposure quantile: {EXPOSURE_QUANTILE}")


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
# 2. a filled intent without an open record, or an open record without loadings for a leg;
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
    net_market: npt.NDArray[np.float64]
    net_sector: npt.NDArray[np.float64]


def read_parts(row: hs.IndexRow) -> RunParts:
    """Read one stored run and split its trading PnL."""
    label = row.point.label
    run_dir = stored_run_dir(root.runs_dir, row.run_id)
    require(run_dir is not None, f"{label}: no stored run {row.run_id}")
    assert run_dir is not None
    stored = read_run_result(run_dir)
    require(stored.run_config_id == row.run_config_id, f"{label}: stored run config ID differs")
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
        abs(trading.sum() - float(bm.pnl_split(tables, g).trading)) < 0.01,
        f"{label}: monthly trading PnL does not sum to the run's",
    )

    records = hm.opened_intents(tables)
    weights = hm.leg_weights(tables.audit_legs, records, eligible)
    loadings = {}
    for record in records:
        require(record.strategy_reference is not None, f"{label}: an open without reference")
        assert record.strategy_reference is not None
        loadings[record.intent_id] = hm.parse_reference(record.strategy_reference).loadings
    group_of = {
        intent: GROUPS[0] if legs.negative_hedge_ratio else GROUPS[1]
        for intent, legs in weights.items()
    }
    filled = {a.intent_id for a in tables.allocations if a.price is not None}
    require(filled <= set(loadings), f"{label}: a filled intent without an open record")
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
    net = np.array([float(x) for x in series.g]) - c * np.array([float(x) for x in series.n])
    net_market, net_sector = am.exposure_ratios(result, MARKET, SECTORS)
    code_identity = stored.provenance["code_identity"]
    require(isinstance(code_identity, str), f"{label}: no code identity")
    return RunParts(
        code_identity=str(code_identity),
        vetoes=bm.vetoes(tables),
        last_session=max(bm.last_ledger_session(tables), max(f.session for f in tables.fills)),
        n=n,
        c=c,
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
        net_market=net_market,
        net_sector=net_sector,
    )


runs: defaultdict[str, dict[hs.Arm, RunParts]] = defaultdict(dict)
for row in index:
    runs[row.point.config_label][row.point.arm] = read_parts(row)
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
# Items of sections 2, 4 and 5, per group of intents. A **negative hedge ratio** puts both
# legs on the same side. Borrow and dividends are not attributed to intents, so the group
# series are trading PnL only. The group's cost is c times its notional: its filled market
# allocations, by month, and its positions open at the end. Crosses carry no cost, so they
# are left out. Means are in basis points of that group notional. Look at whether the
# factor share differs between the groups.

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
# ## 7. Net market and sector exposure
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
# ## 8. Caveats
#
# - Post hoc and descriptive: no test, no interval. The split was chosen after the hedge
#   estimation results were known.
# - The loadings were fitted on log returns of total-return indices; the split applies them
#   to simple price returns. What that mismatch moves lands in the residual part.
# - The loadings are those of the refit that opened the intent, held for the intent's
#   life; the factor model's later refits do not change them.
# - The universe is survivorship-biased: the findings compare arms on the same universe and
#   are no performance claims.
