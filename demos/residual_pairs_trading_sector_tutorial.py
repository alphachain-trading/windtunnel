# %%
"""Residual pairs trading on one sector, step by step.

The notebook runs `ResidualPairsTrading` on large financial stocks with two factors. At
every refit the strategy selects several pairs with the Engle-Granger test. Three
entry conditions decide each entry. A gross exposure cap limits how many intents are open
at once. The notebook reads the strategy's trace kinds back and writes the QuantStats report.

Open it in Jupyter with jupytext (`# %%` cells), run it as a script
(`python demos/residual_pairs_trading_sector_tutorial.py`), or run it cell by cell in an
IDE. The figures appear only in Jupyter; a script run or an IDE console shows the printed
output. To experiment, change a parameter in cell 0 and run the cells after it again.

It needs the extras `windtunnel[yfinance]` and `windtunnel[report]`, and network on the
first start. It uses the snapshot of `demos/financials_snapshot.py`. Cell 1 repeats that
demo's snapshot request, so the snapshot is found, not built again.

The notebook uses the normal data root and keeps its snapshot and download cache. Yahoo
data is for personal use only: do not share the snapshot or the report. A second start with
unchanged code is a repeat run: it reports `reproduced` and reuses the stored trace kinds.
The results are not a basis for decisions; section 10 lists the caveats.
"""

# %%
# %matplotlib inline

# %%
from __future__ import annotations

import json
import logging
import math
from datetime import date
from decimal import Decimal
from itertools import combinations

import numpy as np
import pandas as pd
from matplotlib.axes import Axes
from matplotlib.colors import to_rgb
from matplotlib.figure import Figure

from windtunnel.analysis import read_equity_curve, read_per_intent_pnl
from windtunnel.importers import build_yfinance_snapshot
from windtunnel.kernel import (
    ComponentConfig,
    FillConvention,
    InitialCapital,
    Instrument,
    ParamValue,
    PriceField,
    RefitSchedule,
    RunConfig,
    Session,
    StrategyEntry,
)
from windtunnel.persistence import read_run_result, read_trace
from windtunnel.report import write_report
from windtunnel.run import configure_console_logging, resolve_data_root, run
from windtunnel.snapshot import SnapshotRequest, YfinanceParameters, find_snapshot, read_snapshot

# %% [markdown]
# ## 0. Parameters
#
# This cell holds the strategy's parameters; the initial capital and the cost model are in
# the run config of cell 2. The comment above each parameter says what it does and why it is
# set as it is. Change a value and run the cells after it again to see the effect.

# %%
# ---- Universe ----------------------------------------------------------------------------
# The stocks the strategy may pair, in the snapshot's rank order by share of XLF's net
# assets. The order fixes each pair's first leg and which pair a binding cap vetoes (cell 6).
ELIGIBLE = ("BRK-B", "JPM", "V", "MA", "BAC", "WFC", "GS", "MS", "C", "AXP")
# The market and the sector. They explain the stocks' returns and are never traded.
FACTORS = ("SPY", "XLF")

# ---- Period ------------------------------------------------------------------------------
# The dates of the snapshot. The history before the period start must cover the strategy's
# minimum history (cell 1).
HISTORY_START = Session(date(2014, 10, 1))
PERIOD_START = Session(date(2016, 1, 4))
PERIOD_END = Session(date(2025, 12, 31))

# ---- Factor model ------------------------------------------------------------------------
# Each stock's returns regressed on the factors' returns; the residual returns are what the
# pairs trade. Kind, window and weights are those of
# `demos/residual_pairs_trading_tutorial.py`.
FACTOR_MODEL: dict[str, ParamValue] = {
    # Weighted least squares: recent returns weigh more.
    "kind": "wls",
    "factors": FACTORS,
    "return_type": "log",
    # One year of returns per fit.
    "lookback": 252,
    # A refit is valid only if nearly the whole window has returns.
    "min_observations": 250,
    # A return's weight halves every `half_life` sessions back.
    "half_life": 126,
}

# ---- Pair selection and hedge ------------------------------------------------------------
# The largest Engle-Granger p-value a pair may have: the test's conventional level, and the
# level at which its power (cell 3) and size (section 10) are measured.
MAX_P_VALUE = Decimal("0.05")
PAIR_SELECTION: dict[str, ParamValue] = {
    "kind": "engle_granger",
    "eligible": ELIGIBLE,
    # The lagged differences in the test; the setting at which its power is measured.
    "lags": 1,
    "max_p_value": MAX_P_VALUE,
    # More pairs than the gross exposure cap admits at once, so the cap can bind (cell 6).
    "max_pairs": 5,
}
# The window of the hedge fit and of the test: long enough that the test reliably finds a
# spread that reverts within a few days (power table in cell 3). A fit needs nearly the
# whole window.
HEDGE: dict[str, ParamValue] = {"kind": "ols", "lookback": 126, "min_observations": 125}

# ---- Eligibility windows -----------------------------------------------------------------
# A first or last session narrows an instrument's window of taking part in the fits and
# pairs; the empty tables below leave every window at the instrument's first bar with no
# end. Nothing is narrowed because every instrument trades over the whole period.
ELIGIBILITY_WINDOWS: dict[str, ParamValue] = {"first_sessions": {}, "last_sessions": {}}

# ---- Signal, entries and exits -----------------------------------------------------------
# The z-score of the spread, from an exponentially weighted mean and standard deviation, as
# in `demos/residual_pairs_trading_tutorial.py`.
Z_SCORE: dict[str, ParamValue] = {
    "kind": "ewm",
    "lookback": 126,
    "min_observations": 100,
    "half_life": 63,
}
# Enter when |z| reaches `ENTRY_Z`; exit when z reaches `EXIT_Z`. Both as in
# `demos/residual_pairs_trading_tutorial.py`.
ENTRY_Z = Decimal("2")
EXIT_Z = Decimal("0")
# The lowest allowed `min_decline` of `z_reversal`: any move back toward the mean counts.
MIN_DECLINE = Decimal("0")
# The `min_gain_cost_ratio` of `cost_filter`. The expected gain assumes the spread reverts
# fully to its mean; requiring the cost twice leaves a margin for partial reversion.
MIN_GAIN_COST_RATIO = Decimal("2")
# An entry needs all three conditions (cell 4).
ENTRY_CONDITIONS: tuple[ParamValue, ...] = (
    # |z| is at least `entry_z`.
    {"kind": "z_threshold", "entry_z": ENTRY_Z},
    # z moved back toward the mean by more than `min_decline`.
    {"kind": "z_reversal", "min_decline": MIN_DECLINE},
    # The expected gain covers the estimated round-trip cost `min_gain_cost_ratio` times. The
    # holding period for the borrow cost is a conservative estimate, well above the time stop.
    {
        "kind": "cost_filter",
        "min_gain_cost_ratio": MIN_GAIN_COST_RATIO,
        "expected_holding_days": 100,
    },
)
# Close an intent after about a month of sessions at the latest; then no new entry on the
# pair until the next refit.
EXITS: tuple[ParamValue, ...] = ({"kind": "time_stop", "sessions": 21, "cooldown": "until_refit"},)

# ---- Sizing and risk ---------------------------------------------------------------------
# The gross notional of one intent: a tenth of the initial capital (cell 2).
GROSS_NOTIONAL = "10000"
# The gross exposure cap of the portfolio: fewer intents than `max_pairs` fit under it, so it
# can bind (cell 6).
MAX_GROSS_EXPOSURE = "30000"
# The cap per intent: equal to `GROSS_NOTIONAL`, a guard that never binds.
MAX_INTENT_GROSS_NOTIONAL = GROSS_NOTIONAL

# ---- Run records -------------------------------------------------------------------------
# The trace kinds the run stores; the cells below read them.
TRACE = frozenset(
    {
        "levels",
        "fit",
        "factor_fit",
        "signal",
        "cointegration",
        "z_threshold",
        "z_reversal",
        "cost_filter",
    }
)
STRATEGY_ID = "sector_pairs"

# ---- Derived from the values above; not to change ----------------------------------------
SERIES = (*ELIGIBLE, *FACTORS)
INSTRUMENTS = tuple(Instrument(name) for name in SERIES)
# The candidate pairs in the order of the strategy's records: lexicographic in `ELIGIBLE`
# order, the earlier instrument the first leg.
CANDIDATES = list(combinations(ELIGIBLE, 2))
CANDIDATE_INDEX = {pair: index for index, pair in enumerate(CANDIDATES)}
# The key of a decision of one candidate pair, in every trace kind of the pair.
DECISION = ["session", "first_leg", "second_leg"]

# %% [markdown]
# ## 1. Snapshot
#
# The cell loads the snapshot and plots the normalised closes.
#
# - **Snapshot**: the one that `demos/financials_snapshot.py` builds; the cell builds it if
#   it is missing.
# - **Instruments**: the largest common-stock holdings of XLF at the end of 2025, plus SPY
#   and XLF as **factors**, on the XNYS calendar.
# - **Minimum history**: the sessions up to and including the period start that the strategy
#   needs before its first refit; a run with less fails before its first step.
#
# The printed history count shows how much the snapshot holds before the period. In the
# plot, the stocks are thin dotted lines and the factors thick solid lines.

# %%
data_root = resolve_data_root()
data_root.snapshot_store.mkdir(exist_ok=True)
request = SnapshotRequest(
    instruments=INSTRUMENTS,
    period_start=HISTORY_START,
    period_end=PERIOD_END,
    exchange="XNYS",
    source_parameters=YfinanceParameters(),
)
snapshot_id = find_snapshot(data_root.snapshot_store, request)
if snapshot_id is None:
    snapshot_id = build_yfinance_snapshot(
        data_root.snapshot_store, data_root.download_cache, request
    )
snapshot = read_snapshot(data_root.snapshot_store, snapshot_id)
closes = snapshot.bars.to_pandas().pivot(index="session", columns="instrument", values="close")
print(f"snapshot ID: {snapshot_id}")
history_sessions = int((closes.index <= PERIOD_START).sum())
print(f"history sessions up to and including the period start: {history_sessions}")

fig_closes = Figure(figsize=(10, 5), layout="constrained")
ax = fig_closes.subplots()
for name in SERIES:
    normalised = closes[name] / closes[name].dropna().iloc[0]
    ax.plot(
        normalised.index,
        normalised,
        linewidth=2.0 if name in FACTORS else 1.0,
        linestyle="-" if name in FACTORS else ":",
        alpha=1.0 if name in FACTORS else 0.67,
        label=name,
    )
ax.set_yscale("log")
ax.set_ylabel("close / first close (log scale)")
ax.legend(loc="upper left", ncols=3, fontsize="small")
fig_closes.suptitle("Normalised closes (split-adjusted); the factors (fat) are not traded")
fig_closes  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# The cell plots each instrument's daily log return against the sector factor's, in the same
# colours as above; newer returns are darker. Each line is the instrument's least-squares fit
# on the sector factor alone over the whole snapshot, not the strategy's factor model.

# %%
sector_factor = FACTORS[1]
log_returns = closes.apply(np.log).diff().iloc[1:]
# Alpha by age: 0.5 for the oldest return, 1.0 for the newest.
alpha_by_age = np.linspace(0.5, 1.0, len(log_returns))
fig_returns = Figure(figsize=(7, 7), layout="constrained")
ax = fig_returns.subplots()
for number, name in enumerate(SERIES):
    if name == sector_factor:
        continue
    both = log_returns[[sector_factor, name]].dropna()
    alphas = alpha_by_age[log_returns.index.get_indexer(both.index)]
    ax.scatter(
        both[sector_factor],
        both[name],
        s=1,
        linewidths=0,
        # The colour of the instrument in the closes plot, its alpha by the return's age.
        color=[(*to_rgb(f"C{number % 10}"), alpha) for alpha in alphas],
        label=name,
    )
    # A discreet least-squares line per instrument, over the whole snapshot.
    slope, intercept = np.polyfit(both[sector_factor], both[name], 1)
    span = np.array([both[sector_factor].min(), both[sector_factor].max()])
    ax.plot(span, intercept + slope * span, color=f"C{number % 10}", linewidth=0.8, alpha=0.8)
ax.set_xlabel(f"{sector_factor} daily log return")
ax.set_ylabel("instrument daily log return")
ax.legend(loc="upper left", ncols=3, fontsize="small", markerscale=3)
fig_returns.suptitle(f"Daily log returns (split-adjusted) against {sector_factor}; newer is darker")
fig_returns  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 2. Run
#
# The cell runs the strategy once and reads its trace kinds back. At the last session of
# every ISO week the strategy **refits** in two steps:
#
# 1. **Factor model**: one fit per stock.
# 2. **Pairs**: the pair selection, then the hedge of each selected pair.
#
# The run takes some tens of seconds, because every refit tests every candidate pair. On a
# second start with unchanged code, the printed run outcome reads `reproduced`.


# %%
def run_config(snapshot_id: str) -> RunConfig:
    return RunConfig(
        config_schema_version=1,
        snapshot_id=snapshot_id,
        instruments=INSTRUMENTS,
        history_start=HISTORY_START,
        period_start=PERIOD_START,
        period_end=PERIOD_END,
        fill_convention=FillConvention(1, PriceField.OPEN),
        backend="native",
        initial_capital=InitialCapital(Decimal("100000.00"), "USD"),
        strategies=(
            StrategyEntry(
                id=STRATEGY_ID,
                component="windtunnel.components.strategy:ResidualPairsTrading",
                refit_schedule=RefitSchedule.LAST_SESSION_OF_ISO_WEEK,
                params={
                    "pair_selection": PAIR_SELECTION,
                    "factor_model": FACTOR_MODEL,
                    # No sector groups: every two stocks form a candidate pair, and the
                    # factors explain every stock.
                    "sectors": (),
                    "eligibility_windows": ELIGIBILITY_WINDOWS,
                    "hedge": HEDGE,
                    "z_score": Z_SCORE,
                    "entry_conditions": ENTRY_CONDITIONS,
                    "exit_z": EXIT_Z,
                    "exits": EXITS,
                },
            ),
        ),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction:EqualSize",
            {"gross_notional": GROSS_NOTIONAL},
        ),
        risk_manager=ComponentConfig(
            "windtunnel.components.risk_manager:ExposureLimits",
            {
                "max_gross_exposure": MAX_GROSS_EXPOSURE,
                "max_intent_gross_notional": MAX_INTENT_GROSS_NOTIONAL,
            },
        ),
        # The cost values of demos/first_run.py; regulatory fees are 0 on purpose.
        commission=ComponentConfig(
            "windtunnel.components.commission:IbkrFixed",
            {
                "per_share": "0.005",
                "min_per_order": "1.00",
                "max_pct_of_trade_value": "0.01",
                "sec_fee_rate_on_sale_value": "0",
                "taf_rate_per_share_sold": "0",
                "taf_max_per_trade": "0",
                "cat_rate_per_share": "0",
            },
        ),
        borrow=ComponentConfig(
            "windtunnel.components.borrow:FlatBorrow",
            {"borrow_rate_annual": "0.003", "day_count": "ACT/360"},
        ),
        slippage=ComponentConfig("windtunnel.components.slippage:FixedBpsSlippage", {"bps": "2"}),
    )


# The console shows WARNING and above, not one line per session. The run log still
# holds the INFO lines.
configure_console_logging(logging.WARNING)
# A failed run is not caught: its traceback is printed once.
completed = run(run_config(snapshot_id), data_root=data_root.path, trace=TRACE)
run_dir = completed.run_dir
tables = read_run_result(run_dir).tables


def trace(kind: str) -> pd.DataFrame:
    """One stored trace kind of the strategy, one row per record in emission order."""
    return pd.DataFrame(list(read_trace(run_dir, STRATEGY_ID, kind).rows))


levels, signal, cointegration = trace("levels"), trace("signal"), trace("cointegration")
factor_fit = trace("factor_fit")
cumulative = levels.pivot(
    index="session", columns="instrument", values="cumulative_residual_return"
)
print(f"run ID: {completed.run_id}")
print(f"run outcome: {completed.outcome}")
print(f"run directory: {run_dir}")

# %% [markdown]
# ## 3. Pair selection
#
# The cell counts per refit the candidate pairs tested, passing and selected, and plots how
# often each pair is selected. At every refit the strategy works in three steps:
#
# 1. **Test**: every candidate pair gets the **Engle-Granger test** on its levels.
# 2. **Pass**: a pair passes if its **p-value** is at most `max_p_value`.
# 3. **Select**: the up to `max_pairs` passing pairs with the lowest p-values are selected.
#
# A refit without a passing pair opens nothing new; active intents still exit.
#
# Look at the share of tests that pass, and compare it with the nominal `max_p_value`.
# The printed count of passing pairs per refit can be set against the count expected by
# chance alone, and the chance of at least one false pass.
#
# Power of the **Engle-Granger test** by `hedge.lookback`, as measured for the strategy's
# docstring on synthetic pairs, with that measurement's own `lags` and p-value limit:
#
# | spread half-life | 63 levels | 126 levels | 253 levels |
# |------------------|-----------|------------|------------|
# | 2 sessions       | 0.53      | 0.98       | 1.00       |
# | 10 sessions      | 0.10      | 0.17       | 0.52       |

# %%
selected_tests = cointegration[cointegration["selected"].eq(True)]
tested = cointegration[cointegration["p_value"].notna()]
passes = tested[tested["p_value"] <= float(MAX_P_VALUE)]
per_refit = (
    pd.DataFrame(
        {
            "tested": tested.groupby("session").size(),
            "passing": passes.groupby("session").size(),
            "selected": selected_tests.groupby("session").size(),
        }
    )
    .reindex(cointegration["session"].unique())
    .fillna(0)  # a refit with no passing or no selected pair has no group, so NaN here
    .astype(int)
)
print(f"refits: {len(per_refit)}, with a pair tested: {int((per_refit['tested'] > 0).sum())}")
print(f"candidate pairs: {len(CANDIDATES)}")
print(f"share of tests with p <= {MAX_P_VALUE}: {len(passes) / len(tested):.3f}")
print(f"passing pairs per refit, mean: {per_refit['passing'].mean():.2f}")
print(
    f"with no cointegrated pair, by chance alone: {len(CANDIDATES) * float(MAX_P_VALUE):.2f} "
    f"passing pairs per refit, P(at least one) "
    f"{1 - (1 - float(MAX_P_VALUE)) ** len(CANDIDATES):.2f} (independent tests)"
)
print(
    f"selected pairs per refit: mean {per_refit['selected'].mean():.2f}, "
    f"max {int(per_refit['selected'].max())} (max_pairs {PAIR_SELECTION['max_pairs']})"
)
print(
    "selected pairs per refit, counts:", per_refit["selected"].value_counts().sort_index().to_dict()
)

times_selected = np.full((len(ELIGIBLE), len(ELIGIBLE)), np.nan)
selected_counts = (
    selected_tests.groupby(["first_leg", "second_leg"]).size().reset_index(name="count")
)
for first, second, count in zip(
    selected_counts["first_leg"],
    selected_counts["second_leg"],
    selected_counts["count"],
    strict=True,
):
    times_selected[ELIGIBLE.index(first), ELIGIBLE.index(second)] = count

fig_selection = Figure(figsize=(11, 4.5), layout="constrained")
ax_count, ax_heat = fig_selection.subplots(1, 2)
ax_count.step(per_refit.index, per_refit["passing"], where="post", linewidth=0.6, label="passing")
ax_count.step(per_refit.index, per_refit["selected"], where="post", linewidth=0.8, label="selected")
ax_count.set_ylabel("pairs per refit")
ax_count.legend(loc="upper left")
heat = ax_heat.imshow(times_selected, cmap="viridis")
ax_heat.set_xticks(range(len(ELIGIBLE)), ELIGIBLE, rotation=90)
ax_heat.set_yticks(range(len(ELIGIBLE)), ELIGIBLE)
ax_heat.set_xlabel("second leg")
ax_heat.set_ylabel("first leg")
fig_selection.colorbar(heat, ax=ax_heat, label="refits at which the pair is selected")
fig_selection.suptitle("Pair selection per refit")
fig_selection  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 4. Entry conditions
#
# The cell joins the records of the three entry conditions per decision and counts their
# passes. A pair without an active intent enters only if **all three pass**; all three are
# evaluated at every decision:
#
# - **`z_threshold`**: |z| is at least `entry_z`. Below the mean (z < 0) the spread is bought
#   (long); above it (z > 0) it is sold (short).
# - **`z_reversal`**: z moved toward the mean since the previous session, by more than
#   `min_decline`. Long: z rose. Short: z fell. A move across the mean fails. No value
#   switches it off (`min_decline` ≥ 0); remove it instead (cell 9).
# - **`cost_filter`**: the expected gain, if the spread reverts fully to its mean, exceeds
#   `min_gain_cost_ratio` times the estimated round-trip cost. `expected_holding_days`
#   enters only the borrow part of that cost. An intent that cannot be sized fails too, with
#   its `unsizable_reason`.
#
# Which condition blocks an entry shows in the columns `z_threshold_passes`: they count only
# the decisions where |z| is far enough out. The statistics below them give the estimated
# round-trip cost and the expected gain at those decisions. The histograms show |z| at every
# evaluation, then the decline and the gain-to-cost ratio at the `z_threshold` passes;
# passed records are green, failed ones red, and the dashed lines mark the thresholds.

# %%
conditions = {kind: trace(kind) for kind in ("z_threshold", "z_reversal", "cost_filter")}
for kind, table in conditions.items():
    assert not table.duplicated(DECISION).any(), kind
indexed = {kind: table.set_index(DECISION) for kind, table in conditions.items()}
condition_passed = pd.concat(
    {kind: table["passed"].astype(bool) for kind, table in indexed.items()},
    axis=1,
)
assert not condition_passed.isna().any().any(), "every kind has the same decisions"
gate = condition_passed[condition_passed["z_threshold"]]
summary = pd.DataFrame(
    {
        ("evaluations", "total"): condition_passed.count(),
        ("evaluations", "passes"): condition_passed.sum(),
        ("evaluations", "fails"): (~condition_passed).sum(),
        ("z_threshold_passes", "passes"): gate.sum(),
        ("z_threshold_passes", "fails"): (~gate).sum(),
    }
)
print(summary.to_string())
print(f"all three passed: {int(condition_passed.all(axis=1).sum())}")

cost_filter = indexed["cost_filter"]
unsizable = cost_filter.loc[gate.index, "unsizable_reason"].dropna()
print(
    f"cost_filter failed at a z_threshold pass: {int((~gate['cost_filter']).sum())}, "
    f"of them unsizable: {len(unsizable)}"
)
print("unsizable_reason:", unsizable.value_counts().to_dict())

at_gate = pd.DataFrame(
    {
        "decline": indexed["z_reversal"].loc[gate.index, "decline"],
        "expected_cost": cost_filter.loc[gate.index, "expected_cost"],
        "expected_gain": cost_filter.loc[gate.index, "expected_gain"],
        "gain_cost_ratio": cost_filter.loc[gate.index, "gain_cost_ratio"],
    }
)
print(at_gate.describe().to_string())

# Each histogram stacks the failed records (red) under the passed ones (green).
PASS_FAIL_COLORS = ["tab:red", "tab:green"]


def pass_fail_hist(ax: Axes, values: pd.Series, passed: pd.Series) -> None:
    """A histogram of `values`, the records that failed in red, those that passed in green."""
    bins = np.histogram_bin_edges(values, bins=50).tolist()
    ax.hist([values[~passed], values[passed]], bins=bins, stacked=True, color=PASS_FAIL_COLORS)


abs_z = indexed["z_threshold"]["z_score"].abs()
has_z = abs_z.notna()
decline = at_gate["decline"]
has_decline = decline.notna()
ratio = at_gate["gain_cost_ratio"]
positive_ratio = ratio.notna() & (ratio > 0)

fig_conditions = Figure(figsize=(15, 4), layout="constrained")
ax_z, ax_decline, ax_ratio = fig_conditions.subplots(1, 3)
pass_fail_hist(ax_z, abs_z[has_z], condition_passed["z_threshold"][has_z])
ax_z.axvline(float(ENTRY_Z), color="black", linewidth=0.6, linestyle="--")
ax_z.set_xlabel("|z| at every evaluation")
pass_fail_hist(ax_decline, decline[has_decline], gate["z_reversal"][has_decline])
ax_decline.axvline(float(MIN_DECLINE), color="black", linewidth=0.6, linestyle="--")
ax_decline.set_xlabel("z_reversal decline at a z_threshold pass")
pass_fail_hist(ax_ratio, np.log10(ratio[positive_ratio]), gate["cost_filter"][positive_ratio])
ax_ratio.axvline(math.log10(MIN_GAIN_COST_RATIO), color="black", linewidth=0.6, linestyle="--")
ax_ratio.set_xlabel("log10 of the cost_filter gain_cost_ratio at a z_threshold pass")
fig_conditions.suptitle("Entry conditions: passed (green) and failed (red)")
fig_conditions  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 5. Several intents at once
#
# The cell counts the intents active per session and sums the **gross exposure** of the
# ledger's positions. Intents on different pairs can be open at the same time, even when two
# pairs share a stock. The gross exposure can exceed `MAX_GROSS_EXPOSURE` for two reasons:
#
# - **Price moves**: the cap is checked at the decision's closes, but the fill comes at the
#   next open.
# - **Unchecked closes**: closes are never checked, so a close that nets against another
#   intent's position can raise the gross exposure.
#
# Two printed numbers matter most: the most intents active at once, and the sessions above
# the cap.

# %%
audit = pd.DataFrame(
    [
        {
            "intent_id": r.intent_id,
            "session": r.session,
            "lifecycle": r.lifecycle.value,
            "fate": r.fate.value,
            "reason": r.reason,
            "exit_reason": r.exit_reason,
        }
        for r in tables.audit_records
        if r.strategy_id == STRATEGY_ID
    ]
)
legs_of: dict[tuple[str, date], list[str]] = {}
for leg in tables.audit_legs:
    if leg.strategy_id == STRATEGY_ID and leg.weight is not None:
        legs_of.setdefault((leg.intent_id, leg.session), []).append(leg.instrument)
leg_pairs = pd.DataFrame(
    [
        {
            "intent_id": intent_id,
            "session": session,
            "pair": tuple(sorted(names, key=ELIGIBLE.index)),
        }
        for (intent_id, session), names in legs_of.items()
    ]
)
opens = audit[audit["lifecycle"] == "open"].merge(leg_pairs, on=["intent_id", "session"])
opens["first_leg"] = [pair[0] for pair in opens["pair"]]
opens["second_leg"] = [pair[1] for pair in opens["pair"]]
opens["candidate"] = [CANDIDATE_INDEX[pair] for pair in opens["pair"]]
close_rows = audit[audit["lifecycle"] == "close"]
first_close_session = close_rows.groupby("intent_id")["session"].min()
passed_opens = opens[opens["fate"] == "passed"]
print("fates of the opens:", opens["fate"].value_counts().to_dict())

decisions = pd.Index(sorted(signal["session"].unique()))
active = pd.Series(0, index=decisions)
for intent_id, opened in zip(passed_opens["intent_id"], passed_opens["session"], strict=True):
    ended = first_close_session.get(intent_id)
    active += (decisions >= opened) & (True if ended is None else decisions < ended)
positions = pd.DataFrame(
    [
        {"session": p.session, "gross": abs(p.quantity) * float(p.mark_price)}
        for p in tables.ledger_positions
    ]
)
gross = positions.groupby("session")["gross"].sum()
print(f"most intents active at once: {int(active.max())}")
print(f"sessions with at least two intents active: {int((active >= 2).sum())}")
print(
    f"gross exposure: max {gross.max():.2f}, above {MAX_GROSS_EXPOSURE} at "
    f"{int((gross > float(MAX_GROSS_EXPOSURE)).sum())} sessions"
)

fig_active = Figure(figsize=(10, 6), layout="constrained")
ax_active, ax_gross = fig_active.subplots(2, 1, sharex=True)
ax_active.step(active.index, active, where="post", linewidth=0.8)
ax_active.set_ylabel("intents active")
ax_gross.plot(gross.index, gross, linewidth=0.6, label="gross exposure")
ax_gross.axhline(
    float(MAX_GROSS_EXPOSURE), color="tab:red", linewidth=0.8, linestyle="--", label="cap"
)
ax_gross.set_ylabel("USD")
ax_gross.legend(loc="upper left")
fig_active.suptitle("Intents active and gross exposure per session")
fig_active  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 6. Risk limits and veto order
#
# The cell lists the vetoed `open`s and the sessions where one `open` passed and another was
# vetoed. `ExposureLimits` reviews a decision in two steps:
#
# 1. **Closes**: the decision's closes and reducing updates are applied first.
# 2. **Opens**: the `open`s are checked one by one in **candidate-pair order**, each against
#    everything passed before it.
#
# So under a binding cap the **order of `ELIGIBLE`** decides which pair is vetoed, not the
# signal strength. A later, smaller `open` can still pass after a veto.
#
# The telling count is that of vetoed records with a larger |z| than every passed one; the
# figure shows |z| against the candidate index.

# %%
decision_z = signal.set_index(DECISION)["z_score"]
assert decision_z.index.is_unique
opens["abs_z"] = [
    abs(decision_z[key])
    for key in zip(opens["session"], opens["first_leg"], opens["second_leg"], strict=True)
]
vetoes = opens.loc[
    opens["fate"] == "vetoed",
    ["session", "first_leg", "second_leg", "candidate", "abs_z", "reason"],
].sort_values(["session", "candidate"])
print(f"vetoed opens: {len(vetoes)}, passed opens: {len(passed_opens)}")
print("vetoes per pair:", vetoes.groupby(["first_leg", "second_leg"]).size().to_dict())
print(vetoes.head(15).to_string(index=False))

decided = opens[opens["fate"].isin(["passed", "vetoed"])]
mixed_sessions = [
    session
    for session, group in decided.groupby("session")
    if {"passed", "vetoed"} <= set(group["fate"])
]
mixed = decided[decided["session"].isin(mixed_sessions)].sort_values(["session", "candidate"])
order_holds = larger_z_vetoed = 0
for _, group in mixed.groupby("session"):
    fates = group.groupby("fate")
    order_holds += int(
        group[group["fate"] == "passed"]["candidate"].min()
        < group[group["fate"] == "vetoed"]["candidate"].min()
    )
    larger_z_vetoed += int(fates["abs_z"].max()["vetoed"] > fates["abs_z"].max()["passed"])
print(f"sessions with a passed and a vetoed open: {len(mixed_sessions)}")
print(f"  lowest candidate index passed below the lowest vetoed: {order_holds}")
print(f"  a vetoed record with a larger |z| than every passed one: {larger_z_vetoed}")
print(
    mixed.assign(pair=mixed["first_leg"] + "/" + mixed["second_leg"])[
        ["session", "candidate", "pair", "fate", "abs_z"]
    ]
    .head(20)
    .to_string(index=False)
)

fig_veto = Figure(figsize=(10, 4), layout="constrained")
ax = fig_veto.subplots()
for fate, color in (("passed", "tab:green"), ("vetoed", "tab:red")):
    rows = mixed[mixed["fate"] == fate]
    ax.plot(rows["candidate"], rows["abs_z"], "o", markersize=4, color=color, label=fate, alpha=0.6)
ax.set_xlabel("candidate index of the pair (processing order)")
ax.set_ylabel("|z| at the decision")
ax.legend(loc="upper left")
fig_veto.suptitle("Opens at the sessions where one passed and another was vetoed")
fig_veto  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 7. Outcome
#
# The cell shows the outcome of the run in three parts:
#
# - **Exit reasons**: why each closed intent ended.
# - **Intent PnL**: the PnL of each closed intent, coloured by pair.
# - **Equity curve**: the equity per session.
#
# It also writes the **QuantStats HTML report**, with no benchmark and a risk-free rate of 0.
# Opening the report fetches the favicon of the QuantStats template from `qtpylib.io`.
#
# Watch whether the PnL comes from a few pairs or from many.

# %%
first_close_rows = close_rows.groupby("intent_id", sort=False).first()
print("exit reasons per intent:", first_close_rows["exit_reason"].value_counts().to_dict())

pnl = pd.DataFrame(
    [
        {
            "intent_id": row.intent_id,
            "instrument": row.instrument,
            "filled_quantity": row.filled_quantity,
            "realized_pnl": float(row.realized_pnl),
            "commission": float(row.commission),
        }
        for row in read_per_intent_pnl(run_dir)
        if row.strategy_id == STRATEGY_ID
    ]
)
per_intent = pnl.groupby("intent_id", sort=False).agg(
    open_quantity=("filled_quantity", lambda q: int((q != 0).sum())),
    realized_pnl=("realized_pnl", "sum"),
    commission=("commission", "sum"),
)
closed = per_intent[per_intent["open_quantity"] == 0]
intent_pnl = (closed["realized_pnl"] - closed["commission"]).rename("pnl").reset_index()
pair_of_intent = passed_opens.set_index("intent_id")["pair"]
intent_pnl["pair"] = [" / ".join(pair_of_intent[i]) for i in intent_pnl["intent_id"]]
print(f"closed intents: {len(intent_pnl)}, intent PnL sum {intent_pnl['pnl'].sum():.2f} USD")

equity = read_equity_curve(run_dir)
report = write_report(run_dir)
print(f"total net PnL: {completed.performance_metrics.total_net_pnl}")
print(f"report: {report}")

fig_outcome = Figure(figsize=(10, 8), layout="constrained")
ax_pnl, ax_equity = fig_outcome.subplots(2, 1)
for number, (label, rows) in enumerate(intent_pnl.groupby("pair")):
    positions_of = rows.index.to_numpy()
    ax_pnl.bar(positions_of, rows["pnl"], color=f"C{number % 10}", label=label)
ax_pnl.axhline(0, color="black", linewidth=0.6)
ax_pnl.set_xlabel("closed intents in the order of their opens")
ax_pnl.set_ylabel("USD")
ax_pnl.legend(loc="upper left", fontsize="small", ncols=3)
equity_curve = pd.DataFrame(
    {"session": [row.session for row in equity], "equity": [float(row.equity) for row in equity]}
)
ax_equity.plot(equity_curve["session"], equity_curve["equity"], linewidth=0.8)
ax_equity.axhline(equity_curve["equity"].iloc[0], color="black", linewidth=0.6, linestyle="--")
ax_equity.set_ylabel("USD")
fig_outcome.suptitle("Intent PnL of the closed intents, and the equity curve")
fig_outcome  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 8. Consistency
#
# The cell checks the stored records against each other in two steps:
#
# 1. **z-score**: it recomputes the z-score of every `open` from its strategy reference and
#    the trace `levels`, and compares it with the traced z-score.
# 2. **Factor fit**: it compares the reference's factor constants and loadings with the trace
#    `factor_fit` of its refit.
#
# The relative tolerance allows only another order of the same float operations; swapped
# legs or a stale hedge ratio move z by far more. The printed largest relative difference
# should stay far below it.

# %%
references = {
    r.intent_id: r.strategy_reference
    for r in tables.audit_records
    if r.lifecycle.value == "open" and r.strategy_reference is not None
}
checked = opens.merge(signal[[*DECISION, "mean", "standard_deviation"]], on=DECISION)
assert len(checked) == len(opens) > 0, "no open: nothing to check"
largest = 0.0
for row in checked.to_dict("records"):
    reference = json.loads(references[row["intent_id"]])
    spread_at = (
        cumulative.at[row["session"], row["first_leg"]]
        - reference["hedge_ratio"] * cumulative.at[row["session"], row["second_leg"]]
    )
    z = (spread_at - reference["mean"]) / reference["standard_deviation"]
    traced = decision_z[(row["session"], row["first_leg"], row["second_leg"])]
    assert math.isclose(z, traced, rel_tol=1e-9, abs_tol=0), (row["intent_id"], z)
    assert (row["mean"], row["standard_deviation"]) == (
        reference["mean"],
        reference["standard_deviation"],
    ), row["intent_id"]
    refit_fit = factor_fit[factor_fit["session"] == date.fromisoformat(reference["refit_session"])]
    assert len(refit_fit) == len(ELIGIBLE) * len(FACTORS), row["intent_id"]
    for leg_id, model in reference["legs"].items():
        for factor, loading in model["loadings"].items():
            record = refit_fit[
                (refit_fit["instrument"] == leg_id) & (refit_fit["factor"] == factor)
            ]
            assert record["constant"].tolist() == [model["constant"]], (row["intent_id"], leg_id)
            assert record["loading"].tolist() == [loading], (row["intent_id"], leg_id, factor)
    largest = max(largest, abs(z - traced) / abs(traced))
print(f"z-score consistent at {len(checked)} opens, largest relative difference {largest:.3g}")

# %% [markdown]
# ## 9. Experiment
#
# Change a parameter in cell 0 and run cells 2 to 8 again; start from cell 1 if the
# instruments or the period change. A changed parameter gives a new run ID. Ideas:
#
# - `MAX_P_VALUE = Decimal("0.0011")`, about the Bonferroni threshold: `max_p_value` divided
#   by the number of candidate pairs. Far fewer pairs pass, so there are fewer opens and
#   vetoes (cell 3). The test's size at that level is not measured.
# - `MAX_GROSS_EXPOSURE = "50000"`: the cap admits `max_pairs` intents at once (cell 6).
# - `ELIGIBLE` in another order: the first leg of each pair and the veto order change.
# - `min_decline` 0.1 in `ENTRY_CONDITIONS`: only a clear move toward the mean passes.
# - Without `z_reversal`: remove it from `ENTRY_CONDITIONS`, from `TRACE` and from cell 4.

# %% [markdown]
# ## 10. Caveats
#
# The results are not a basis for decisions and not evidence that the strategy works. They
# come from one run with parameters fixed in advance. Tuning them on this outcome overfits.
#
# - **Survivorship bias**: only companies still listed at the period end can be chosen.
#   Financials that failed or were acquired during the period are missing.
# - **Look-ahead bias**: ranking by size at the period end picks the companies that grew most.
#   That was not known at the period start.
# - **Both biases** typically push the results up (Brown, Goetzmann, Ibbotson and Ross 1992,
#   "Survivorship bias in performance studies").
# - **XLF overlaps the stocks**: they are its ten largest holdings, so their XLF loadings are
#   inflated. Its composition changes within the period: real estate left in 2016, and V and
#   MA joined with the 2023 GICS change. Yahoo records its real-estate distribution as a split.
# - **False passes**: with every candidate pair tested at `max_p_value`, some pairs pass per
#   refit by chance alone; cell 3 prints the expected count and the chance of at least one
#   false pass. The test's size is above its nominal level in the external measurement
#   below; at other window lengths it is not measured. A selected pair is no proof of
#   cointegration.
# - **Costs**: regulatory fees are set to 0.
#
# The size of the test on independent random walks. The rows and the nominal level describe
# the setups of that external measurement, not this notebook's parameters:
#
# | factor fit         | levels    | repetitions | size at nominal 0.05 |
# |--------------------|-----------|-------------|----------------------|
# | OLS                | 63 or 253 | 2000        | 0.059 to 0.075       |
# | WLS, half-life 126 | 253       | 2000        | up to 0.12           |

# %%
