# %%
"""Does the hedge estimator matter for residual pairs?

**Question.** Holding everything else equal, does estimating the hedge ratio by PCA instead
of OLS, or on residual returns instead of cumulative residual returns (levels), improve the
risk-adjusted result of the strategy after costs? The method was fixed before the first
run; this notebook only computes it.

**Arms and grid.** Each **arm** is one hedge estimator: `kind` ols or pca, fitted on
levels or on returns. The **baseline** arm is ols on levels, the estimator of research 01.
A **grid point** is one parameter combination of research 01's grid without the
cointegration filter. Each grid point runs once per arm, at zero commission and slippage.
The hedge window covers the same sessions in every arm, so every arm runs the same
Engle-Granger tests and selects the same pairs.

**Metric.** The annualised **Sharpe ratio** of monthly net PnL G_m - c * N_m: the mean
over the sample standard deviation, times the square root of the months per year. G and N
are research 01's net PnL at zero cost and traded notional. c is the run's own commission
on its fills divided by its N, plus a constant slippage.

**Test.** A **contrast** is, for one arm, the mean over the grid points of (Sharpe ratio
of the arm - Sharpe ratio of the baseline, same grid point). Its interval comes from a
circular block bootstrap over calendar months, with the same resampled months for every
grid point and arm. The contrasts share one Bonferroni-corrected family level. An interval
above zero reads as better than the baseline, below zero as worse. An interval that
contains zero reads as no difference detected; that is no claim that the estimators are
equal. No single grid point is selected or highlighted.

**Data.** The runs come from `hedge_sweep.py`, which stores them in the normal data root
with the trace kinds `cointegration` and `fit`. The notebook reads the run index
`hedge_runs.csv`, the stored runs and the snapshot; it never runs one. The sessions of the
hold-out take no part in any run.

Run it as a script (`python research/02-hedge-estimation/hedge_estimation.py`) or cell by
cell in an IDE. It reads the index beside itself; without `__file__` it looks in the
working directory and in `research/02-hedge-estimation/` below it. Reading the stored runs
takes the longest; section 1 prints its time.
"""

# %%
# %matplotlib inline

# %%
from __future__ import annotations

import sys
import time
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from statistics import median
from typing import Any

import numpy as np
import numpy.typing as npt
import pandas as pd
from matplotlib.figure import Figure

from windtunnel.analysis import read_equity_curve, read_performance_metrics, read_trades
from windtunnel.components.commission import IbkrFixed
from windtunnel.engine import data_view, load_market_data
from windtunnel.engine.mark_price import mark_prices
from windtunnel.kernel import Instrument, Session
from windtunnel.persistence import read_run_result, read_trace, stored_run_dir
from windtunnel.run import resolve_data_root
from windtunnel.snapshot import read_snapshot

# %% [markdown]
# ## 0. Parameters
#
# The cell finds the folder of this notebook and puts it and research 01's folder on the
# path. It sets the parameters, which were fixed before the first run:
#
# - `BLOCK`: the block length of the bootstrap in months. It keeps the serial dependence
#   of monthly PnL inside a block; research 01 uses the same length.
# - `RESAMPLES`: the number of bootstrap resamples, enough for stable percentiles in the
#   tails that the Bonferroni correction asks for.
# - `SEED`: the seed of the one index matrix that every grid point and arm share, so the
#   contrasts differ only through the runs, not through resampling noise.
# - `SLIPPAGE_BPS`: the constant one-way slippage in c, research 01's value, so the cost
#   model is the same.
# - `HOLD_OUT_START`: the first session of the hold-out. The notebook stops if a fill or a
#   ledger session of any run reaches it, which shows that the hold-out stayed untouched.
# - `TOLERANCE`: the largest relative error allowed between a recorded hedge ratio and the
#   one the run's estimator gives on the rebuilt levels. The rebuild repeats the strategy's
#   arithmetic on the same inputs, so only floating-point noise is allowed.
# - `BASELINE` and `OTHER_ARMS`: the arm every contrast is taken against, and the arms
#   compared with it.

# %%
if "__file__" in globals():
    RESEARCH_DIR = Path(__file__).resolve().parent
else:
    _candidates = [
        Path.cwd() / "hedge_runs.csv",
        Path.cwd() / "research" / "02-hedge-estimation" / "hedge_runs.csv",
    ]
    _found = [path.parent for path in _candidates if path.is_file()]
    if not _found:
        raise FileNotFoundError(
            "hedge_runs.csv: not found at " + " or ".join(str(p) for p in _candidates)
        )
    RESEARCH_DIR = _found[0]
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))
if str(RESEARCH_DIR.parent / "01-breakeven-cost") not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR.parent / "01-breakeven-cost"))

# The folders are no packages; they are on the path from the cell above.
import breakeven_metrics as bm
import breakeven_sweep as bs
import hedge_metrics as hm
import hedge_sweep as hs

BLOCK = 3
RESAMPLES = 10_000
SEED = 0
SLIPPAGE_BPS = Decimal(bs.SLIPPAGE_BPS)
HOLD_OUT_START = date(2022, 1, 1)
TOLERANCE = 1e-9
BASELINE = hs.Arm(*hs.BASELINE)
OTHER_ARMS = [arm for arm in hs.ARMS if arm != BASELINE]
print(f"block {BLOCK} months, {RESAMPLES} resamples, seed {SEED}")
print(f"c_slip {SLIPPAGE_BPS} bps one way; hold-out starts {HOLD_OUT_START}")
print(f"hedge ratio reproduction tolerance (relative): {TOLERANCE}")
print(
    f"Bonferroni percentiles: {100 * hm.LOWER_QUANTILE:.4f} % and "
    f"{100 * hm.UPPER_QUANTILE:.4f} % ({hm.CONTRASTS} contrasts, joint {hm.FAMILY_ALPHA:.0%})"
)
print(f"baseline {BASELINE.label}; arms {[arm.label for arm in OTHER_ARMS]}")
print(
    f"grid: max_p_value {hs.MAX_P_VALUE}, gross notional {hs.GROSS_NOTIONAL} per intent, "
    "zero commission and slippage"
)


def require(condition: bool, message: str) -> None:
    """Stop the notebook with `message` unless `condition` holds."""
    if not condition:
        raise AssertionError(message)


# %% [markdown]
# ## 1. The runs and their checks
#
# The cell reads the run index and loads the snapshot once. From the snapshot it builds the
# total-return index of the strategy's instruments, masked as the strategy masks it, and the
# mark prices of the last session. Then it reads the arms of each grid point together.
# These checks stop the notebook:
#
# 1. a run config ID that differs from the grid, or a missing or repeated run;
# 2. more than one code identity, or a run that is not reproducible;
# 3. a first ledger session other than the period start, a ledger session or fill on or
#    after `HOLD_OUT_START`, or runs that cover different months;
# 4. an Engle-Granger test (observations, statistic and p-value per refit and pair) that
#    differs between the arms of a grid point;
# 5. a recorded hedge ratio that the run's estimator does not reproduce, within
#    `TOLERANCE`, on levels rebuilt from the snapshot and the open record's constants and
#    loadings;
# 6. a market part of the intents' traded notionals that differs from the fills' part of N.
#
# A run with a veto is invalid; its grid point is dropped from every arm and printed. Look
# at the printed counts: the tested pair refits, the reproduced hedge ratios and the valid
# grid points.

# %%
started = time.monotonic()
base = bs.load_base_config()
index = hs.read_index(hs.INDEX_FILE)
hs.check_index(index, base)
root = resolve_data_root()
(strategy,) = base.strategies
strategy_params: Any = strategy.params
print(f"snapshot ID: {base.snapshot_id}")
print(f"data root: {root.path}")
print(f"runs in the index: {len(index)}")

snapshot = read_snapshot(root.snapshot_store, base.snapshot_id)
split_factors = snapshot.split_factors()
commission = IbkrFixed(base.commission.params)
market = load_market_data(snapshot, base.instruments, base.history_start, base.period_end)
view = data_view(market, market.sessions[-1])
eligible = tuple(Instrument(i) for i in strategy_params["pair_selection"]["eligible"])
factors_of = hm.factors_by_instrument(strategy_params)
columns = tuple(sorted({*eligible, *(f for fs in factors_of.values() for f in fs)}))
windows_param = strategy_params["eligibility_windows"]
total_return = hm.masked_index(
    view,
    columns,
    {Instrument(k): Session(v) for k, v in windows_param["first_sessions"].items()},
    {Instrument(k): Session(v) for k, v in windows_param["last_sessions"].items()},
)
marks = {instrument: mark.price for instrument, mark in mark_prices(view).items()}
print(f"snapshot sessions {view.sessions[0]} to {view.sessions[-1]}, {len(columns)} instruments")


@dataclass(frozen=True)
class Opened:
    """The opened intents of one run or arm, one entry per intent in `rho`, `negative`,
    `small_leg` and `traded`; `pnl` and `notional` hold the intents with a trade only, in
    the same order. An intent opened on the last session has no fill and no trade."""

    rho: npt.NDArray[np.float64]
    negative: npt.NDArray[np.bool_]
    small_leg: npt.NDArray[np.bool_]
    traded: npt.NDArray[np.bool_]
    pnl: list[Decimal]
    notional: list[Decimal]


@dataclass(frozen=True)
class RunSummary:
    """What the notebook keeps of one stored run."""

    point: hs.HedgePoint
    code_identity: str
    reproducible: bool
    first_ledger: date
    last_session: date
    vetoes: int
    opens: int
    unsizable: int
    selected_with_rejected_hedge: int
    largest_error: float
    g: Decimal
    n: Decimal
    c_bps: Decimal
    months: tuple[str, ...]
    g_m: tuple[Decimal, ...]
    n_m: tuple[Decimal, ...]
    intents: Opened

    @property
    def net(self) -> npt.NDArray[np.float64]:
        return hm.net_monthly(self.g_m, self.n_m, self.c_bps)


def summarize(row: hs.IndexRow) -> tuple[RunSummary, dict[hm.TestKey, hm.TestValues]]:
    """Read one stored run, check its hedge ratios and reduce it to its aggregates; also
    return its Engle-Granger tests."""
    label = row.point.label
    run_dir = stored_run_dir(root.runs_dir, row.run_id)
    require(run_dir is not None, f"{label}: no stored run {row.run_id}")
    assert run_dir is not None
    stored = read_run_result(run_dir)
    require(stored.run_config_id == row.run_config_id, f"{label}: stored run config ID differs")
    tables = stored.tables
    code_identity = stored.provenance["code_identity"]
    require(isinstance(code_identity, str), f"{label}: no code identity")
    cointegration = read_trace(run_dir, strategy.id, "cointegration").rows

    g = read_performance_metrics(run_dir).total_net_pnl
    capital = Decimal(str(base.initial_capital.amount))
    series = bm.monthly_series(tables, read_equity_curve(run_dir), capital)
    n = bm.traded_notional(tables)
    require(sum(series.n, Decimal(0)) == n, f"{label}: monthly N does not sum to N")
    require(sum(series.g, Decimal(0)) == g, f"{label}: monthly G does not sum to G")
    unsizable, opens = bm.unsizable_opens(tables)

    kind, fit_on = row.point.arm.kind, row.point.arm.fit_on
    _, min_observations = hs.hedge_window(row.point.formation, fit_on)
    windows = hm.ResidualWindows(
        view.sessions, columns, total_return, factors_of, row.point.formation,
        row.point.formation,
    )  # fmt: skip
    records = hm.opened_intents(tables)
    weights = hm.leg_weights(tables.audit_legs, records, eligible)
    pnl_of: defaultdict[str, Decimal] = defaultdict(Decimal)
    for trade in read_trades(run_dir):
        pnl_of[trade.intent_id] += trade.pnl
    require(set(pnl_of) <= {r.intent_id for r in records}, f"{label}: a trade of no opened intent")
    notional_of, market_part = hm.intent_notional(tables, marks)
    require(
        market_part == bm.fill_notional(tables),
        f"{label}: the market part of the intents' notionals differs from the fills' part of N",
    )
    largest_error = 0.0
    rho: list[float] = []
    for record in records:
        require(record.strategy_reference is not None, f"{label}: an open without reference")
        assert record.strategy_reference is not None
        reference = hm.parse_reference(record.strategy_reference)
        legs = weights[record.intent_id]
        levels = windows.levels(legs.first, legs.second, reference)
        beta = hm.reproduced_hedge_ratio(levels, kind, fit_on, min_observations)
        require(beta is not None, f"{label}, {record.intent_id}: rebuilt levels rejected")
        assert beta is not None
        largest_error = max(largest_error, hm.relative_error(beta, reference.hedge_ratio))
        rho.append(hm.residual_correlation(levels))
    require(
        largest_error <= TOLERANCE,
        f"{label}: a hedge ratio is not reproduced (relative error {largest_error:.3g})",
    )
    traded = [r.intent_id for r in records if r.intent_id in pnl_of]
    summary = RunSummary(
        point=row.point,
        code_identity=str(code_identity),
        reproducible=stored.reproducible,
        first_ledger=min(r.session for r in tables.ledger_cash),
        last_session=max(bm.last_ledger_session(tables), max(f.session for f in tables.fills)),
        vetoes=bm.vetoes(tables),
        opens=opens,
        unsizable=unsizable,
        selected_with_rejected_hedge=hm.selected_with_rejected_hedge(cointegration),
        largest_error=largest_error,
        g=g,
        n=n,
        c_bps=bm.commission_bps(tables, commission, split_factors) + SLIPPAGE_BPS,
        months=series.months,
        g_m=series.g,
        n_m=series.n,
        intents=Opened(
            rho=np.array(rho),
            negative=np.array([weights[r.intent_id].negative_hedge_ratio for r in records]),
            small_leg=np.array([weights[r.intent_id].near_single_stock for r in records]),
            traded=np.array([r.intent_id in pnl_of for r in records]),
            pnl=[pnl_of[i] for i in traded],
            notional=[notional_of[i] for i in traded],
        ),
    )
    return summary, hm.engle_granger_tests(cointegration)


rows_of: defaultdict[str, dict[hs.Arm, hs.IndexRow]] = defaultdict(dict)
for row in index:
    rows_of[row.point.config_label][row.point.arm] = row
runs: dict[str, dict[hs.Arm, RunSummary]] = {}
tested_pairs: list[int] = []
for grid_label, by_arm in rows_of.items():
    require(set(by_arm) == set(hs.ARMS), f"{grid_label}: not every arm is in the index")
    summaries: dict[hs.Arm, RunSummary] = {}
    baseline_tests: dict[hm.TestKey, hm.TestValues] = {}
    for arm in hs.ARMS:  # baseline first
        summaries[arm], tests = summarize(by_arm[arm])
        if arm == BASELINE:
            baseline_tests = tests
            tested_pairs.append(sum(1 for v in tests.values() if v[2] is not None))
            continue
        differing = hm.differing_tests(baseline_tests, tests)
        require(
            not differing,
            f"{grid_label}: {len(differing)} Engle-Granger tests differ between "
            f"{BASELINE.label} and {arm.label}, e.g. {differing[:3]}",
        )
    runs[grid_label] = summaries
    print(f"{grid_label}: read, {time.monotonic() - started:.0f} s")

checked = [s for by_arm in runs.values() for s in by_arm.values()]
require(len(checked) == len(index), "not every run of the index was read")
require(len({s.code_identity for s in checked}) == 1, "the runs have more than one code identity")
require(all(s.reproducible for s in checked), "a run is not reproducible")
require(
    all(s.first_ledger == bs.PERIOD_START for s in checked),
    "a run does not start at the period start",
)
require(
    all(s.last_session < HOLD_OUT_START for s in checked), "a session of the hold-out entered a run"
)
require(all(s.months == checked[0].months for s in checked), "the runs cover different months")
require(all(s.n > 0 for s in checked), "a run has no traded notional")
print(f"one code identity: {checked[0].code_identity[:16]}…, all runs reproducible")
print(
    f"first ledger session {checked[0].first_ledger}; last ledger session or fill "
    f"{max(s.last_session for s in checked)}; months {len(checked[0].months)} "
    f"({checked[0].months[0]} to {checked[0].months[-1]})"
)
print(
    f"Engle-Granger tests identical in all {len(hs.ARMS)} arms of all {len(runs)} grid "
    f"points ({min(tested_pairs)} to {max(tested_pairs)} tested pair refits per grid point)"
)
print(
    f"hedge ratios reproduced for {sum(len(s.intents.rho) for s in checked)} opened intents, "
    f"largest relative error {max(s.largest_error for s in checked):.3g}"
)
print("market part of the intents' notionals equals the fills' part of N in every run")
print(f"read in {time.monotonic() - started:.0f} s")

invalid = sorted(label for label, by_arm in runs.items() if any(s.vetoes for s in by_arm.values()))
valid = {label: by_arm for label, by_arm in runs.items() if label not in invalid}
print(f"grid points with a veto in any arm (dropped from every arm): {len(invalid)} {invalid}")
require(bool(valid), "no valid grid point is left")
print(f"valid grid points: {len(valid)}")

# %% [markdown]
# ## 2. The contrasts
#
# The cell builds one index matrix of the circular block bootstrap. It resamples the
# monthly net PnL of every valid run with it, the same months for every grid point and arm.
# For each arm it prints the contrast against the baseline, its Bonferroni interval and its
# reading, and the mean Sharpe ratio of the arm and of the baseline. Look at whether an
# interval lies wholly on one side of zero.

# %%
labels = list(valid)
n_months = len(checked[0].months)
indices = bm.circular_block_indices(np.random.default_rng(SEED), n_months, BLOCK, RESAMPLES)
nets = {arm: [valid[label][arm].net for label in labels] for arm in hs.ARMS}
sharpes = {arm: np.array([float(hm.sharpe(x)) for x in nets[arm]]) for arm in hs.ARMS}
contrasts = {arm: hm.contrast(nets[arm], nets[BASELINE], hm.sharpe, indices) for arm in OTHER_ARMS}
contrast_table = pd.DataFrame(
    [
        {
            "arm": arm.label,
            "mean_difference": item.estimate,
            "lower": item.lower,
            "upper": item.upper,
            "reading": hm.reading(item),
            "mean_sharpe_arm": sharpes[arm].mean(),
            "mean_sharpe_baseline": sharpes[BASELINE].mean(),
        }
        for arm, item in contrasts.items()
    ]
)
print(f"grid points: {len(labels)}; months: {n_months}")
print(
    contrast_table.round(
        {"mean_difference": 3, "lower": 3, "upper": 3, "mean_sharpe_arm": 3,
         "mean_sharpe_baseline": 3}
    ).to_string(index=False)
)  # fmt: skip

# %% [markdown]
# ## 3. Chart
#
# The chart shows each contrast with its Bonferroni interval. An interval that lies wholly
# on one side of the zero line is a detected difference.

# %%
fig = Figure(figsize=(7, 3.5), layout="constrained")
ax = fig.subplots()
positions = np.arange(len(OTHER_ARMS))
estimates = np.array([contrasts[arm].estimate for arm in OTHER_ARMS])
lowers = np.array([contrasts[arm].lower for arm in OTHER_ARMS])
uppers = np.array([contrasts[arm].upper for arm in OTHER_ARMS])
ax.errorbar(estimates, positions, xerr=[estimates - lowers, uppers - estimates], fmt="o", capsize=4)
ax.axvline(0, color="grey", linewidth=0.8)
ax.set_yticks(positions, [f"{arm.label}\nminus {BASELINE.label}" for arm in OTHER_ARMS])
ax.invert_yaxis()
ax.set_xlabel(
    f"mean paired difference of the annualised Sharpe ratio over {len(labels)} grid points\n"
    f"({100 * hm.LOWER_QUANTILE:.2f} % to {100 * hm.UPPER_QUANTILE:.2f} % bootstrap interval)"
)
ax.set_title("Hedge estimator against the baseline, after costs")
fig  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 4. Secondary results (descriptive, no test)
#
# The table has one row per arm. It shows the contrast of the **breakeven cost** (G / N in
# basis points) with its interval, from the same percentiles and resampled months as
# section 2. It also shows the median breakeven cost and the number of grid points in which
# the arm's Sharpe ratio is above the baseline's. The opens, those rejected as unsizable
# and N are summed over the valid grid points; the baseline's row has no contrast.


# %%
def cell(totals: Mapping[Any, Any], key: Any, value: Any) -> Any:
    """`value(totals[key])`, or NaN if the group or contrast `key` is absent."""
    return value(totals[key]) if key in totals else np.nan


def g_and_n(summary: RunSummary) -> npt.NDArray[np.float64]:
    """The (2, months) array of a run's G_m (row 0) and N_m (row 1)."""
    return np.array([[float(x) for x in summary.g_m], [float(x) for x in summary.n_m]])


series_of = {arm: [g_and_n(valid[label][arm]) for label in labels] for arm in hs.ARMS}
breakeven_contrasts = {
    arm: hm.contrast(series_of[arm], series_of[BASELINE], hm.breakeven_statistic, indices)
    for arm in OTHER_ARMS
}
beats = {arm: int((sharpes[arm] > sharpes[BASELINE]).sum()) for arm in OTHER_ARMS}
secondary_rows = []
for arm in hs.ARMS:
    by_grid_point = [valid[label][arm] for label in labels]
    opens = sum(s.opens for s in by_grid_point)
    unsizable = sum(s.unsizable for s in by_grid_point)
    secondary_rows.append(
        {
            "arm": arm.label,
            "BE_difference": cell(breakeven_contrasts, arm, lambda c: c.estimate),
            "BE_lower": cell(breakeven_contrasts, arm, lambda c: c.lower),
            "BE_upper": cell(breakeven_contrasts, arm, lambda c: c.upper),
            "median_BE": median(float(bm.breakeven_bps(s.g, s.n)) for s in by_grid_point),
            "beats_baseline": cell(beats, arm, lambda k: k),
            "opens": opens,
            "unsizable": unsizable,
            "unsizable_pct": 100 * unsizable / opens,
            "N_billion": float(sum((s.n for s in by_grid_point), Decimal(0))) / 1e9,
            "median_c_bps": median(float(s.c_bps) for s in by_grid_point),
        }
    )
print(
    pd.DataFrame(secondary_rows).round(
        {"BE_difference": 3, "BE_lower": 3, "BE_upper": 3, "median_BE": 3, "unsizable_pct": 2,
         "N_billion": 2, "median_c_bps": 3}
    ).to_string(index=False)
)  # fmt: skip
rejected = {
    arm.label: sum(valid[label][arm].selected_with_rejected_hedge for label in labels)
    for arm in hs.ARMS
}
print(f"selected pair refits whose hedge estimation was rejected: {rejected}")

# %% [markdown]
# ## 5. Hedge ratios of the opened intents
#
# The recorded leg weights of each opened intent give two groups. A **negative hedge
# ratio** puts both legs on the same side. A **small leg** is below `hm.SMALL_LEG_SHARE` of
# the gross notional, close to a single-stock position. The shares count every opened
# intent; trade PnL per traded notional counts the intents with a trade.
#
# An intent's **traded notional** is |quantity| x price over all its filled allocations,
# market and crossed, plus its position open at the end at the last session's mark. Its
# market part equals the fills' part of N, as section 1 checks. The crosses come on top, so
# the group notionals exceed N, by the printed ratio.


# %%
def pooled(arm: hs.Arm) -> Opened:
    """The opened intents of an arm, over all valid grid points."""
    parts = [valid[label][arm].intents for label in labels]
    return Opened(
        rho=np.concatenate([p.rho for p in parts]),
        negative=np.concatenate([p.negative for p in parts]),
        small_leg=np.concatenate([p.small_leg for p in parts]),
        traded=np.concatenate([p.traded for p in parts]),
        pnl=[x for p in parts for x in p.pnl],
        notional=[x for p in parts for x in p.notional],
    )


def totals_by(intents: Opened, group: list[str]) -> dict[str, hm.GroupTotals]:
    """The totals of the intents with a trade per group; `group` names the group of every
    opened intent."""
    traded_groups = [name for name, t in zip(group, intents.traded, strict=True) if t]
    keys = [str(k) for k in range(len(traded_groups))]
    return hm.group_totals(
        dict(zip(keys, traded_groups, strict=True)),
        dict(zip(keys, intents.pnl, strict=True)),
        dict(zip(keys, intents.notional, strict=True)),
    )


intents_of = {arm: pooled(arm) for arm in hs.ARMS}
require(not any(np.isnan(intents_of[arm].rho).any() for arm in hs.ARMS), "a rho is not a number")


def bps(totals: hm.GroupTotals) -> float:
    return totals.pnl_per_notional_bps


hedge_rows = []
for arm in hs.ARMS:
    intents = intents_of[arm]
    sign = totals_by(intents, ["negative" if x else "positive" for x in intents.negative])
    size = totals_by(intents, ["small leg" if x else "balanced" for x in intents.small_leg])
    n_total = sum((valid[label][arm].n for label in labels), Decimal(0))
    hedge_rows.append(
        {
            "arm": arm.label,
            "opened": len(intents.rho),
            "traded": int(intents.traded.sum()),
            "negative_pct": 100 * intents.negative.mean(),
            "small_leg_pct": 100 * intents.small_leg.mean(),
            "bps_positive": cell(sign, "positive", bps),
            "bps_negative": cell(sign, "negative", bps),
            "bps_balanced": cell(size, "balanced", bps),
            "bps_small_leg": cell(size, "small leg", bps),
            "notional_over_N": float(sum(intents.notional, Decimal(0)) / n_total),
        }
    )
print(f"small leg below {hm.SMALL_LEG_SHARE:.0%} of the gross notional")
print(
    pd.DataFrame(hedge_rows)
    .round({"negative_pct": 2, "small_leg_pct": 2, "bps_positive": 3, "bps_negative": 3,
            "bps_balanced": 3, "bps_small_leg": 3, "notional_over_N": 3})
    .to_string(index=False)
)  # fmt: skip

# %% [markdown]
# ## 6. Residual correlation of the legs
#
# The **residual correlation** rho is the correlation of the two legs' daily residual
# returns in the hedge window of the intent's refit, the same sessions in every arm. The
# first table shows its distribution per arm over every opened intent. The second shows
# trade PnL per traded notional in basis points, in fixed buckets of rho with the edges
# `hm.RHO_EDGES`, over the intents with a trade; each bucket's share of them is in brackets.

# %%
quantiles = (0.05, 0.25, 0.5, 0.75, 0.95)
print(
    pd.DataFrame(
        [
            {
                "arm": arm.label,
                "mean": intents_of[arm].rho.mean(),
                **{f"q{int(100 * q):02d}": np.quantile(intents_of[arm].rho, q) for q in quantiles},
            }
            for arm in hs.ARMS
        ]
    )
    .round(3)
    .to_string(index=False)
)
print(f"rho bucket edges: {hm.RHO_EDGES}")
bucket_rows = []
for arm in hs.ARMS:
    intents = intents_of[arm]
    buckets = [hm.bucket_of(float(x)) for x in intents.rho]
    totals = totals_by(intents, buckets)
    shares = Counter(b for b, t in zip(buckets, intents.traded, strict=True) if t)
    traded_count = int(intents.traded.sum())
    bucket_rows.append(
        {"arm": arm.label}
        | {
            name: f"{totals[name].pnl_per_notional_bps:.3f} "
            f"({100 * shares[name] / traded_count:.1f} %)"
            if name in totals
            else "-"
            for name in hm.RHO_BUCKETS
        }
    )
print(pd.DataFrame(bucket_rows).to_string(index=False))
print(f"notebook done in {time.monotonic() - started:.0f} s")

# %% [markdown]
# ## 7. Caveats
#
# - The universe consists of stocks still listed when the snapshot was built, so survivors
#   are overrepresented. Findings are comparisons between hedge estimators on this universe,
#   not performance claims.
# - The grid points share their stocks and sessions. The contrast and its bootstrap
#   interval keep that dependence; the count of grid points in which an arm beats the
#   baseline does not, and it is descriptive only.
# - The Engle-Granger test runs on the ols-on-levels spread in every arm. Without the
#   cointegration filter it selects every tested pair, so it favours no arm.
# - No bound on the hedge ratio is applied; section 5 shows how often an arm trades close
#   to a single stock.
# - c counts the commission of fills only, plus a constant slippage. The commission of
#   positions open at the end is not in it. The intents' notionals of sections 5 and 6
#   exceed N by the crosses; the Sharpe ratio and the breakeven cost use N.
# - Intents opened on the last session have no fill and no trade. They count in the shares
#   and the rho distribution, not in PnL per traded notional.
# - The in-sample years are the only years used. The hold-out stays closed.
# - Yahoo data is for personal use only: do not share the snapshot or price data. The
#   notebook shows only aggregated results.
