# %%
"""Residual pairs trading on one pair, step by step.

The notebook runs `ResidualPairsTrading` on one fixed pair of stocks with two factors. It
goes from the raw prices through the factor model, the cumulative residual returns, the
hedge and the z-score to the entries, intents and the outcome. Each step has its own cell
with a plot or a printed table.

Open it in Jupyter with jupytext (`# %%` cells), run it as a script
(`python demos/residual_pairs_trading_tutorial.py`), or run it cell by cell in an IDE. The
figures appear only in Jupyter; a script run or an IDE console shows the printed output. To
experiment, change a parameter in cell 0 and run the cells after it again.

It needs the extras `windtunnel[yfinance]` and `windtunnel[report]`, and network on the
first start. It builds a snapshot of the pair and its factors from yfinance once and reuses
it on later starts. It runs the strategy with the trace kinds `levels`, `fit`, `factor_fit`
and `signal`, reads them back and writes the QuantStats HTML report under
`<run dir>/reports/`.

The notebook uses the normal data root and keeps its snapshot and download cache. Yahoo
data is for personal use only: do not share the snapshot or the report. A second start with
unchanged code is a repeat run: it reports `reproduced` and reuses the stored trace kinds.
The results are not a basis for decisions; section 14 lists the caveats. Everything here
uses only the public windtunnel API.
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

import numpy as np
import pandas as pd
from matplotlib.axes import Axes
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
# set as it is. The parameters were fixed before any result and are not tuned. Change a value
# and run the cells after it again to see the effect.

# %%
# ---- Pair and factors --------------------------------------------------------------------
# The two legs, two payment networks. The first is the reference leg of the spread, with
# weight 1; the strategy trades this one pair (`pair_selection` of kind "fixed").
PAIR = ("V", "MA")
# The market and the sector. They explain the legs' returns and are never traded. Both legs
# moved to Financials in the 2023 GICS change, hence XLF as the sector.
FACTORS = ("SPY", "XLF")

# ---- Period ------------------------------------------------------------------------------
# The dates of the snapshot. The history before the period start must cover the strategy's
# minimum history (cell 1).
HISTORY_START = Session(date(2014, 10, 1))
PERIOD_START = Session(date(2016, 1, 4))
PERIOD_END = Session(date(2025, 12, 31))

# ---- Factor model ------------------------------------------------------------------------
# Each leg's returns regressed on the factors' returns; the residual returns are what the
# pair trades.
FACTOR_MODEL: dict[str, ParamValue] = {
    # Weighted least squares: recent returns weigh more.
    "kind": "wls",
    "factors": FACTORS,
    "return_type": "log",
    # One year of returns per fit, as in Avellaneda and Lee (2010).
    "lookback": 252,
    # A refit needs most of the window: a single missing bar does not invalidate it.
    "min_observations": 200,
    # A return's weight halves every `half_life` sessions back: a half-year decay, as in
    # Avellaneda and Lee (2010).
    "half_life": 126,
}

# ---- Eligibility windows -----------------------------------------------------------------
# A first or last session narrows an instrument's window of taking part in the fits and
# pairs; the empty tables below leave every window at the instrument's first bar with no
# end. Nothing is narrowed because every instrument trades over the whole period.
ELIGIBILITY_WINDOWS: dict[str, ParamValue] = {"first_sessions": {}, "last_sessions": {}}

# ---- Hedge and z-score -------------------------------------------------------------------
# The window of the hedge fit on the cumulative residual returns: about a quarter of a year of
# sessions, as in Avellaneda and Lee (2010). A fit needs most of the window: a single missing
# bar does not invalidate it.
HEDGE: dict[str, ParamValue] = {"kind": "ols", "lookback": 63, "min_observations": 50}
# The exponentially weighted mean and standard deviation of the spread over the last
# sessions. The weights put them on the time scale of the hedge window and the holding
# period, and let the mean follow a drift of the model that was frozen at the entry. A
# decision needs most of the window.
Z_SCORE: dict[str, ParamValue] = {
    "kind": "ewm",
    "lookback": 126,
    "min_observations": 100,
    "half_life": 63,
}

# ---- Entries and exits -------------------------------------------------------------------
# Enter when |z| reaches `ENTRY_Z`; exit when z reaches `EXIT_Z`, the mean: the classic exit
# (Gatev, Goetzmann and Rouwenhorst, 2006).
ENTRY_Z = Decimal("2")
EXIT_Z = Decimal("0")
# Close an intent that has not reverted after about a trading month of sessions; then no new
# entry on the pair until the next refit. The time stop shows the cooldown.
EXITS: tuple[ParamValue, ...] = ({"kind": "time_stop", "sessions": 21, "cooldown": "until_refit"},)

# ---- Sizing ------------------------------------------------------------------------------
# The gross notional of one intent: a tenth of the initial capital (cell 2).
GROSS_NOTIONAL = "10000"

# ---- Run records -------------------------------------------------------------------------
# The trace kinds the run stores; the cells below read them.
TRACE = frozenset({"levels", "fit", "factor_fit", "signal"})
# The strategy's ID in the run config and in its trace.
STRATEGY_ID = "residual_pairs"

# ---- Derived from the values above; not to change ----------------------------------------
FIRST, SECOND = PAIR
SERIES = (*PAIR, *FACTORS)
INSTRUMENTS = tuple(Instrument(name) for name in SERIES)

# %% [markdown]
# ## 1. Snapshot
#
# The cell loads the snapshot of the pair and its factors, or builds it on the first start,
# and plots each close with its dividends.
#
# - **Snapshot**: the split-adjusted daily bars and the cash dividends of the legs and the
#   factors. The request names the XNYS calendar, whose sessions fit every ticker of the request
#   (see `demos/yfinance_snapshot.py`).
# - **Factors**: the strategy only reads their prices and never trades them.
# - **Minimum history**: the sessions up to and including the period start that the strategy
#   needs before its first refit.
#
# The printed history count shows how much the snapshot holds before the period. In the plots,
# look for the green markers: they are the ex-sessions of the dividends.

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
bars = snapshot.bars.to_pandas()
dividends = snapshot.dividends.to_pandas()
closes = bars.pivot(index="session", columns="instrument", values="close")
print(f"snapshot ID: {snapshot_id}")
history_sessions = int((closes.index <= PERIOD_START).sum())
print(f"history sessions up to and including the period start: {history_sessions}")

fig_closes = Figure(figsize=(10, 8), layout="constrained")
for ax, name in zip(fig_closes.subplots(len(SERIES), 1, sharex=True), SERIES, strict=True):
    ax.plot(closes.index, closes[name], linewidth=0.8, label=f"{name} close")
    ex = dividends.loc[dividends["instrument"] == name, "ex_session"]
    ax.plot(ex, closes[name].reindex(ex), "v", color="tab:green", label="dividend ex-session")
    ax.set_ylabel("USD" if name in PAIR else "USD, factor")
    ax.legend(loc="upper left")
fig_closes.suptitle("Closes (split-adjusted) and dividends; the factors are not traded")
fig_closes  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 2. Run
#
# The cell defines the run config and runs `ResidualPairsTrading` once with the trace
# selection. Besides the run result, the run stores the strategy's trace records of the
# selected kinds, and the cells below read them. The printed run ID, outcome and directory
# identify the run. A second start with unchanged code reports `reproduced` and reuses the
# stored trace kinds.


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
                # When the strategy refits.
                refit_schedule=RefitSchedule.LAST_SESSION_OF_ISO_WEEK,
                params={
                    "pair_selection": {"kind": "fixed", "pair": PAIR},
                    "factor_model": FACTOR_MODEL,
                    # No sector groups: every two stocks form a candidate pair, and the
                    # factors explain every stock.
                    "sectors": (),
                    "eligibility_windows": ELIGIBILITY_WINDOWS,
                    "hedge": HEDGE,
                    "z_score": Z_SCORE,
                    "entry_conditions": ({"kind": "z_threshold", "entry_z": ENTRY_Z},),
                    "exit_z": EXIT_Z,
                    "exits": EXITS,
                },
            ),
        ),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction:EqualSize",
            {"gross_notional": GROSS_NOTIONAL},
        ),
        risk_manager=ComponentConfig("windtunnel.components.risk_manager:PassThrough", {}),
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


levels, fit, factor_fit, signal = (
    trace("levels"),
    trace("fit"),
    trace("factor_fit"),
    trace("signal"),
)
log_index = levels.pivot(index="session", columns="instrument", values="log_total_return_index")
cumulative = levels.pivot(
    index="session", columns="instrument", values="cumulative_residual_return"
)
print(f"run ID: {completed.run_id}")
print(f"run outcome: {completed.outcome}")
print(f"run directory: {run_dir}")

# %% [markdown]
# ## 3. Total return
#
# The strategy works on the log total-return index of each leg and each factor: the close with
# the cash dividends reinvested. The trace `levels` holds the legs' (one record per decision
# and leg), and the cell plots the index against the log close, both from 0 at the first
# session of the period. Look at the two lines: they are equal until the first dividend, and
# the index rises above the close with each dividend after it.

# %%
fig_total_return = Figure(figsize=(10, 5), layout="constrained")
for ax, leg in zip(fig_total_return.subplots(2, 1, sharex=True), PAIR, strict=True):
    log_close = np.log(closes[leg].reindex(log_index.index))
    ax.plot(
        log_index.index, log_close - log_close.dropna().iloc[0], linewidth=0.8, label="log close"
    )
    ax.plot(
        log_index.index,
        log_index[leg] - log_index[leg].dropna().iloc[0],
        linewidth=0.8,
        label="log total-return index",
    )
    ax.set_ylabel(leg)
    ax.legend(loc="upper left")
fig_total_return.suptitle("Close vs. total-return index, log, from the period start")
fig_total_return  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 4. Factor model
#
# At every refit the strategy fits a factor model per leg: a weighted least-squares regression
# of the leg's log return on a constant and the **factors**' log returns over the last
# `factor_model.lookback` + 1 sessions, with weights that halve every `factor_model.half_life`
# sessions back. The trace `factor_fit` holds the constant and the loadings, one record per
# refit, leg and factor (the constant repeats per factor). The cell prints the refit counts
# and plots the constant and the loadings per refit; look for the red marks of the invalid
# refits (trace `fit`). `demos/factor_model_tutorial.py` shows in pictures how this regression
# creates the residual returns.

# %%
# A refit is invalid, and keeps the previous fit, if its window holds fewer than
# `factor_model.min_observations` returns, the regression of a leg is rank-deficient, or the hedge
# of cell 6 is invalid.
valid_fits = fit[fit["valid"]]
invalid_fits = fit[~fit["valid"]]
print(f"refits: {len(fit)}, valid {len(valid_fits)}, invalid {len(invalid_fits)}")

adopted = factor_fit.dropna(subset=["loading"])
fig_factor_model = Figure(figsize=(10, 7), layout="constrained")
axes = fig_factor_model.subplots(len(PAIR), 2, sharex=True, squeeze=False)
for (ax_constant, ax_loading), leg in zip(axes, PAIR, strict=True):
    of_leg = adopted[adopted["instrument"] == leg]
    constants = of_leg[of_leg["factor"] == FACTORS[0]]
    ax_constant.step(constants["session"], constants["constant"], where="post", linewidth=0.8)
    for factor in FACTORS:
        loadings = of_leg[of_leg["factor"] == factor]
        ax_loading.step(
            loadings["session"], loadings["loading"], where="post", linewidth=0.8, label=factor
        )
    for ax, values in ((ax_constant, constants["constant"]), (ax_loading, of_leg["loading"])):
        ax.plot(
            invalid_fits["session"],
            np.full(len(invalid_fits), values.min()),
            "x",
            color="tab:red",
            label="invalid refit",
        )
        ax.legend(loc="upper left")
    ax_constant.set_ylabel(f"{leg}: constant")
    ax_loading.set_ylabel(f"{leg}: loading")
fig_factor_model.suptitle("Factor model per refit: constant and loadings")
fig_factor_model  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 5. Cumulative residual return
#
# The **residual return** of a leg is its return minus the fitted constant and the loadings
# times the factor returns. The strategy accumulates them from the first valid session of the
# factor window: the cumulative residual return (trace `levels`, under the fit in force). The
# cell plots, per leg, the log total-return index and the cumulative residual return, each
# from its first value. The shaded difference is what the constant and the factors explain,
# plus the jumps between fits. This chain follows Avellaneda and Lee (2010), "Statistical
# arbitrage in the U.S. equities market"; everything after it is the strategy's own design.

# %%
# The two curves can start at different sessions: the log total-return index starts at the first
# session of the period, the cumulative residual return at the first session with a fitted state.
# At every valid refit the accumulation restarts at the new window's first valid session, so the
# cumulative residual return jumps.
fig_cumulative = Figure(figsize=(10, 7), layout="constrained")
for ax, leg in zip(fig_cumulative.subplots(2, 1, sharex=True), PAIR, strict=True):
    total = log_index[leg] - log_index[leg].dropna().iloc[0]
    residual = cumulative[leg] - cumulative[leg].dropna().iloc[0]
    ax.plot(total.index, total, linewidth=0.8, label="log total-return index")
    ax.plot(residual.index, residual, linewidth=0.8, label="cumulative residual return")
    ax.fill_between(
        total.index, residual.to_numpy(), total.to_numpy(), alpha=0.2, label="constant and factors"
    )
    ax.set_ylabel(leg)
    ax.legend(loc="upper left")
fig_cumulative.suptitle("Total return and cumulative residual return, from the period start")
fig_cumulative  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 6. Hedge
#
# On the cumulative residual returns of the last `hedge.lookback` sessions the strategy
# estimates the **hedge ratio** β by OLS with intercept of the first leg's on the second's,
# and the spread's mean and standard deviation over the same window (trace `fit`). A refit is
# invalid, and keeps the previous fit, if the factor model is invalid (cell 4), the window
# holds fewer than `hedge.min_observations` valid sessions, a leg is constant in it, or the
# spread's standard deviation is 0. The cell plots β, mean and standard deviation per refit;
# look for the red marks of the invalid refits.

# %%
fig_refit = Figure(figsize=(10, 7), layout="constrained")
for ax, field in zip(
    fig_refit.subplots(3, 1, sharex=True),
    ("hedge_ratio", "mean", "standard_deviation"),
    strict=True,
):
    ax.step(valid_fits["session"], valid_fits[field], where="post", linewidth=0.8)
    ax.plot(
        invalid_fits["session"],
        np.full(len(invalid_fits), valid_fits[field].min()),
        "x",
        color="tab:red",
        label="invalid refit",
    )
    ax.set_ylabel(field)
    ax.legend(loc="upper left")
fig_refit.suptitle("Hedge fit per refit")
fig_refit  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 7. Spread
#
# The **spread** s is the first leg's cumulative residual return minus β times the second's,
# under the fit in force: that of the last valid refit at or before the decision's session
# (`signal.fit_session`). A refit runs before the decision of its session, so the spread jumps
# where a refit changes the factor model or β. The cell plots the spread with the fit's mean
# and a band of `ENTRY_Z` standard deviations around it. Under `Z_SCORE` kinds `rolling` and
# `ewm` the entries use the mean and standard deviation of the last sessions instead (under
# `ewm` weighted by their age), so the band shows the fit's, not the entry thresholds; under
# `frozen` it shows the entry thresholds.

# %%
in_force = (
    signal[["session", "fit_session"]]
    .merge(valid_fits.rename(columns={"session": "fit_session"}), on="fit_session")
    .set_index("session")
)
spread = cumulative[FIRST].reindex(in_force.index) - in_force["hedge_ratio"] * cumulative[
    SECOND
].reindex(in_force.index)
band = float(ENTRY_Z) * in_force["standard_deviation"]

fig_spread = Figure(figsize=(10, 4), layout="constrained")
ax = fig_spread.subplots()
ax.plot(spread.index, spread, linewidth=0.6, label="spread")
ax.step(in_force.index, in_force["mean"], where="post", color="black", linewidth=0.6, label="mean")
ax.step(in_force.index, in_force["mean"] + band, where="post", color="tab:red", linewidth=0.6)
ax.step(
    in_force.index,
    in_force["mean"] - band,
    where="post",
    color="tab:red",
    linewidth=0.6,
    label=f"mean ± {ENTRY_Z} sd",
)
ax.legend(loc="upper left")
fig_spread.suptitle("Spread of the cumulative residual returns under the fit in force")
fig_spread  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 8. z-score and signals
#
# The cell prints the actions, the blocked signals and the exit reasons, and plots the
# **z-score** with the thresholds and the signals. The z-score is z = (s - mean) / sd at every
# decision (trace `signal`, which holds the mean and standard deviation used). Look at the
# markers:
#
# - open: without an active intent, z at or beyond `ENTRY_Z` opens a long or short spread (the
#   **entry condition** `z_threshold`, the only one configured).
# - close: the z-score of the active intent (dotted) reaches `EXIT_Z`, or the **time stop**
#   closes the intent.
# - blocked: a signal that opened nothing, by the active intent, by the **cooldown** after a
#   time stop (until the next valid refit), or by an unwind.

# %%
# Under `frozen` the mean and standard deviation are those of the fit; under `rolling` and `ewm`
# they are recomputed over the last sessions of the window `Z_SCORE` sets, under `ewm` weighted by
# their age. An active intent keeps the factor model and β of its entry; under `rolling` and `ewm`
# its mean and standard deviation are recomputed at every decision. The markers show the first
# `close` row of each intent with its exit reason; an unwind sends its `close` again at every
# decision until the intent book shows the intent closed.
records = pd.DataFrame(
    [
        {
            "intent_id": r.intent_id,
            "session": r.session,
            "lifecycle": r.lifecycle.value,
            "exit_reason": r.exit_reason,
        }
        for r in tables.audit_records
        if r.strategy_id == STRATEGY_ID
    ]
)
close_rows = records[records["lifecycle"] == "close"]
first_closes = close_rows.groupby("intent_id", sort=False).first().reset_index()
print("actions:", signal["action"].value_counts().to_dict())
print("blocked signals by reason:", signal["blocked"].value_counts().to_dict())
print("exit reasons per intent:", first_closes["exit_reason"].value_counts().to_dict())
print("exit reasons per close row:", close_rows["exit_reason"].value_counts().to_dict())


def draw_thresholds(ax: Axes) -> None:
    """The entry thresholds ±`ENTRY_Z` and the exit thresholds ±`EXIT_Z`, one line each."""
    for levels_at, color in (({ENTRY_Z, -ENTRY_Z}, "tab:red"), ({EXIT_Z, -EXIT_Z}, "black")):
        for level in sorted(levels_at):
            ax.axhline(float(level), color=color, linewidth=0.6, linestyle="--")


z_at = signal.set_index("session")
fig_signals = Figure(figsize=(10, 4.5), layout="constrained")
ax = fig_signals.subplots()
ax.plot(z_at.index, z_at["z_score"], linewidth=0.5, color="tab:blue", label="z")
ax.plot(
    z_at.index,
    z_at["exit_z_score"],
    ":",
    linewidth=0.8,
    color="tab:purple",
    label="z of the intent",
)
draw_thresholds(ax)
opens = z_at[z_at["action"] == "open"]
ax.plot(opens.index, opens["z_score"], "^", color="tab:green", label="open")
for reason, rows in first_closes.groupby("exit_reason"):
    at = z_at.loc[rows["session"]]
    y = at["exit_z_score"].fillna(at["z_score"])
    ax.plot(at.index, y, "o", markersize=4, label=f"close: {reason}")
for reason, rows in z_at[z_at["blocked"].notna()].groupby("blocked"):
    ax.plot(rows.index, rows["z_score"], "x", markersize=4, label=f"blocked: {reason}")
ax.set_ylabel("z")
ax.legend(loc="upper left", fontsize="small", ncols=3)
fig_signals.suptitle("z-score, thresholds and signals")
fig_signals  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 9. One intent in detail
#
# The cell picks the first intent closed by the z-score exit; set `INTENT_ID` to another
# intent ID to see that one. It prints the intent's `open`, its first `close` and its exit
# reason. It also prints the leg weights of the `open`, +1 / -β for long spread and -1 / +β
# for short spread, and the strategy reference recorded with the `open`: the hedge ratio, the
# mean and standard deviation of its decision, and per leg the constant and the loadings of
# its factor model. The figure shows the intent's z-score under the fit of its entry, from the
# `open` to its first `close`.

# %%
INTENT_ID = str(
    first_closes.loc[first_closes["exit_reason"] == "z_score_exit", "intent_id"].iloc[0]
)
(open_record,) = [
    r for r in tables.audit_records if r.intent_id == INTENT_ID and r.lifecycle.value == "open"
]
intent_close = first_closes[first_closes["intent_id"] == INTENT_ID].iloc[0]
path = z_at.loc[open_record.session : intent_close["session"]]
legs = [
    (leg.instrument, leg.weight)
    for leg in tables.audit_legs
    if leg.intent_id == INTENT_ID and leg.session == open_record.session
]
print(f"intent {INTENT_ID}: open {open_record.session}, first close {intent_close['session']}")
print(f"exit reason: {intent_close['exit_reason']}")
reference = json.loads(str(open_record.strategy_reference))
print(
    f"strategy reference: refit session {reference['refit_session']}, "
    f"hedge ratio {reference['hedge_ratio']:.4f}, mean {reference['mean']:.4f}, "
    f"standard deviation {reference['standard_deviation']:.4f}"
)
for leg_id, model in reference["legs"].items():
    shown = ", ".join(f"{factor} {value:+.4f}" for factor, value in model["loadings"].items())
    print(f"  {leg_id}: constant {model['constant']:+.6f}, loadings {shown}")
print("leg weights:", ", ".join(f"{instrument} {weight:+.4f}" for instrument, weight in legs))

fig_intent = Figure(figsize=(8, 4), layout="constrained")
ax = fig_intent.subplots()
ax.plot(path.index[:1], path["z_score"].iloc[:1], "^", color="tab:green", label="open (entry z)")
ax.plot(path.index, path["exit_z_score"], "-o", markersize=3, label="z of the intent")
draw_thresholds(ax)
ax.set_ylabel("z")
ax.legend(loc="best")
fig_intent.autofmt_xdate()
fig_intent.suptitle(f"Intent {INTENT_ID}: {intent_close['exit_reason']}")
fig_intent  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 10. From intent to order
#
# Sizing turns the leg weights into a **target** quantity per leg (`EqualSize`: the gross
# notional split by the weights). The **proposed order** is the change to the target, and the
# fill comes at the next session's open. The cell prints, per leg of the intent of cell 9, the
# audit legs, its allocations with fill price and commission, and its per-intent PnL; look at
# how target, proposed order and fill follow one another. The bars show the **intent PnL**
# (realized PnL minus commission) of every closed intent.

# %%
intent_legs = pd.DataFrame(
    [
        {
            "session": leg.session,
            "instrument": leg.instrument,
            "weight": leg.weight,
            "target": leg.target,
            "proposed_order": leg.proposed_order,
            "end_state": leg.end_state,
        }
        for leg in tables.audit_legs
        if leg.intent_id == INTENT_ID
    ]
)
intent_allocations = pd.DataFrame(
    [
        {
            "session": a.session,
            "instrument": a.instrument,
            "kind": a.kind.value,
            "quantity": a.quantity,
            "fill_session": a.fill_session,
            "outcome": a.outcome.value,
            "price": a.price,
            "commission": a.commission_share,
        }
        for a in tables.allocations
        if a.intent_id == INTENT_ID
    ]
)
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
print(intent_legs.to_string(index=False))
print(intent_allocations.to_string(index=False))
print(pnl[pnl["intent_id"] == INTENT_ID].to_string(index=False))

per_intent = pnl.groupby("intent_id", sort=False).agg(
    open_quantity=("filled_quantity", lambda q: int((q != 0).sum())),
    realized_pnl=("realized_pnl", "sum"),
    commission=("commission", "sum"),
)
closed = per_intent[per_intent["open_quantity"] == 0]
intent_pnl = closed["realized_pnl"] - closed["commission"]

fig_pnl = Figure(figsize=(10, 4), layout="constrained")
ax = fig_pnl.subplots()
colors = ["tab:green" if value >= 0 else "tab:red" for value in intent_pnl]
ax.bar(range(len(intent_pnl)), intent_pnl, color=colors)
ax.set_xlabel("closed intents in the order of their opens")
ax.set_ylabel("USD")
fig_pnl.suptitle("Intent PnL of the closed intents")
fig_pnl  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 11. Outcome
#
# The cell reads the equity curve, writes the QuantStats HTML report of the run (no benchmark,
# risk-free rate 0), and prints the total net PnL and the report path. The figure plots the
# equity curve with its starting level as a dashed line. Opening the report fetches the
# favicon of the QuantStats template from `qtpylib.io`.

# %%
equity = read_equity_curve(run_dir)
report = write_report(run_dir)
print(f"total net PnL: {completed.performance_metrics.total_net_pnl}")
print(f"report: {report}")

fig_equity = Figure(figsize=(10, 4), layout="constrained")
ax = fig_equity.subplots()
equity_curve = pd.DataFrame(
    {"session": [row.session for row in equity], "equity": [float(row.equity) for row in equity]}
)
ax.plot(equity_curve["session"], equity_curve["equity"], linewidth=0.8)
ax.axhline(equity_curve["equity"].iloc[0], color="black", linewidth=0.6, linestyle="--")
ax.set_ylabel("USD")
fig_equity.suptitle("Equity curve")
fig_equity  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 12. Consistency
#
# The cell recomputes the z-score at every `open` from the `open`'s strategy reference in the
# run result (hedge ratio, mean and standard deviation of its decision) and that session's
# cumulative residual returns in the trace `levels`. It compares the result with the traced
# z-score, mean and standard deviation, and the reference's constants and loadings with the
# trace `factor_fit` of its refit session. The relative tolerance allows only another order of
# the same float operations; a real error (swapped legs, the wrong hedge ratio, a stale mean
# or standard deviation) moves z by far more. Look at the printed line: any mismatch stops the
# cell with an assertion, and the line shows the largest relative difference.

# %%
references = {
    r.intent_id: r.strategy_reference
    for r in tables.audit_records
    if r.lifecycle.value == "open" and r.strategy_reference is not None
}
checked = signal[signal["action"] == "open"]
assert len(checked) > 0, "no open: nothing to check"
largest = 0.0
for row in checked.to_dict("records"):
    reference = json.loads(references[row["intent_id"]])
    first_value = cumulative.at[row["session"], FIRST]
    second_value = cumulative.at[row["session"], SECOND]
    spread_at = first_value - reference["hedge_ratio"] * second_value
    z = (spread_at - reference["mean"]) / reference["standard_deviation"]
    assert math.isclose(z, row["z_score"], rel_tol=1e-9, abs_tol=0), (row["intent_id"], z)
    assert (row["mean"], row["standard_deviation"]) == (
        reference["mean"],
        reference["standard_deviation"],
    ), row["intent_id"]
    refit_fit = factor_fit[factor_fit["session"] == date.fromisoformat(reference["refit_session"])]
    assert len(refit_fit) == len(PAIR) * len(FACTORS), row["intent_id"]
    for leg_id, model in reference["legs"].items():
        for factor, loading in model["loadings"].items():
            record = refit_fit[
                (refit_fit["instrument"] == leg_id) & (refit_fit["factor"] == factor)
            ]
            assert record["constant"].tolist() == [model["constant"]], (row["intent_id"], leg_id)
            assert record["loading"].tolist() == [loading], (row["intent_id"], leg_id, factor)
    largest = max(largest, abs(z - row["z_score"]) / abs(row["z_score"]))
print(f"z-score consistent at {len(checked)} opens, largest relative difference {largest:.3g}")

# %% [markdown]
# ## 13. Experiment
#
# Change a parameter in cell 0 and run cells 2 to 12 again, from cell 1 if the pair, the
# factors or the period change. A new parameter gives a new run ID and a new run; the snapshot
# is reused unless the pair, the factors or the period change. Ideas:
#
# - `FACTORS = ("SPY",)`: without the sector factor, the second entry of `FACTORS`; the loadings
#   and the cumulative residual returns change with the factor model. The request changes, so
#   the first start downloads a new snapshot (network).
# - `Z_SCORE = {"kind": "frozen"}`: mean and standard deviation stay those of the fit, and the
#   band of cell 7 shows the entry thresholds (under `ewm` it draws the fit's, not the
#   weighted window's).
# - `EXITS = ()`: no time stop; intents stay open until the spread reverts.
# - `ENTRY_Z = Decimal("2.5")`: fewer, more extreme entries (the `entry_z` of the
#   `z_threshold` entry condition).

# %% [markdown]
# ## 14. Caveats
#
# The results are not a basis for decisions and not evidence that the strategy works. They
# come from one run with parameters fixed before any result and not tuned; tuning them on this
# outcome overfits.
#
# - **Survivorship bias**: V and MA were chosen with today's knowledge, from companies still
#   listed.
# - **XLF and the legs**: V and MA joined XLF only with the 2023 GICS change, so before that
#   XLF was not their sector. Yahoo records XLF's real-estate distribution of 2016 as a split
#   (see `demos/financials_snapshot.py`).
# - **No cointegration test**: the pair is fixed, so the strategy trades its spread whether or
#   not it reverts.
# - **Costs**: regulatory fees are set to 0.

# %%
