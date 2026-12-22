# %%
"""Pairs trading, step by step.

The notebook runs `PairsTrading` on one pair of stocks, from the raw prices to the entries,
intents and the outcome. Each step has its own cell with a plot or a printed table. The
strategy trades the spread of the two legs and enters when it is far from its mean.

Open it in Jupyter with jupytext (`# %%` cells), run it as a script
(`python demos/pairs_trading_tutorial.py`), or run it cell by cell in an IDE. The figures
appear only in Jupyter; a script run or an IDE console shows the printed output. To
experiment, change a parameter in cell 0 and run the cells after it again.

It needs the extras `windtunnel[yfinance]` and `windtunnel[report]`, and network on the
first start. It builds a snapshot of the pair from yfinance once and reuses it on later
starts. It runs the strategy with the trace kinds `levels`, `fit` and `signal`, reads them
back and writes the QuantStats HTML report under `<run dir>/reports/`.

The notebook uses the normal data root and keeps its snapshot and download cache. Yahoo
data is for personal use only: do not share the snapshot or the report. A second start with
unchanged code is a repeat run: it reports `reproduced` and reuses the stored trace kinds.
The results are not a basis for decisions; section 12 lists the caveats. Everything here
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
# set as it is. Values marked as chosen by trying were tried out in this notebook to show the
# mechanics; they are not tuned on the results. Change a value and run the cells after it
# again to see the effect.

# %%
# ---- Pair --------------------------------------------------------------------------------
# The two legs. The first is the reference leg of the spread, with weight 1. Both run closely
# related businesses; the other pair below fits the same parameters.
PAIR = ("KO", "PEP")
# PAIR = ("GM", "F")

# ---- Period ------------------------------------------------------------------------------
# The dates of the snapshot. The history before the period start must cover the strategy's
# minimum history (cell 1).
HISTORY_START = Session(date(2014, 10, 1))
PERIOD_START = Session(date(2016, 1, 4))
PERIOD_END = Session(date(2025, 12, 31))

# ---- Hedge and z-score -------------------------------------------------------------------
# The window of the hedge fit, about a year of sessions, and the fewest valid sessions a
# refit needs: nearly the whole window. Chosen by trying.
HEDGE: dict[str, ParamValue] = {
    "kind": "ols",
    "fit_on": "levels",
    "lookback": 252,
    "min_observations": 250,
}
# The mean and standard deviation of the spread over the last sessions, about half a year,
# instead of those of the fit; a decision needs nearly the whole window. Chosen by trying.
Z_SCORE: dict[str, ParamValue] = {"kind": "rolling", "lookback": 126, "min_observations": 125}

# ---- Entries and exits -------------------------------------------------------------------
# Enter when |z| reaches `ENTRY_Z`; exit when z reaches `EXIT_Z`, the mean. The entry at a
# multiple of the standard deviation and the exit at the mean follow Gatev, Goetzmann and
# Rouwenhorst (2006); their distance method is not implemented here.
ENTRY_Z = Decimal("2.0")
EXIT_Z = Decimal("0")
# Close an intent that has not reverted after the time stop's sessions, about two months;
# then no new entry on the pair until the next refit. Without a stop an intent can stay open
# for years, and `until_refit` shows signals blocked by the cooldown. The length was chosen
# by trying.
EXITS: tuple[ParamValue, ...] = ({"kind": "time_stop", "sessions": 42, "cooldown": "until_refit"},)

# ---- Sizing ------------------------------------------------------------------------------
# The gross notional of one intent: a tenth of the initial capital (cell 2).
GROSS_NOTIONAL = "10000"

# ---- Run records -------------------------------------------------------------------------
# The trace kinds the run stores; the cells below read them.
TRACE = frozenset({"levels", "fit", "signal"})
# The strategy's ID in the run config and in its trace.
STRATEGY_ID = "pairs"

# ---- Derived from the values above; not to change ----------------------------------------
FIRST, SECOND = PAIR
INSTRUMENTS = (Instrument(FIRST), Instrument(SECOND))

# %% [markdown]
# ## 1. Snapshot
#
# The cell loads the snapshot of the pair, or builds it on the first start, and plots each
# leg's close with its dividends.
#
# - **Snapshot**: the split-adjusted daily bars and the cash dividends of both legs. The request
#   names the XNYS calendar, whose sessions fit every ticker of the request (see
#   `demos/yfinance_snapshot.py`).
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

fig_closes = Figure(figsize=(10, 5), layout="constrained")
for ax, leg in zip(fig_closes.subplots(2, 1, sharex=True), PAIR, strict=True):
    ax.plot(closes.index, closes[leg], linewidth=0.8, label=f"{leg} close")
    ex = dividends.loc[dividends["instrument"] == leg, "ex_session"]
    ax.plot(ex, closes[leg].reindex(ex), "v", color="tab:green", label="dividend ex-session")
    ax.set_ylabel("USD")
    ax.legend(loc="upper left")
fig_closes.suptitle("Closes (split-adjusted) and dividends")
fig_closes  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 2. Run
#
# The cell defines the run config and runs `PairsTrading` once with the trace selection.
# Besides the run result, the run stores the strategy's trace records of the selected kinds,
# and the cells below read them. The printed run ID, outcome and directory identify the run. A
# second start with unchanged code reports `reproduced` and reuses the stored trace kinds.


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
                component="windtunnel.components.strategy:PairsTrading",
                # When the strategy refits. Chosen by trying.
                refit_schedule=RefitSchedule.LAST_SESSION_OF_MONTH,
                params={
                    "pair": PAIR,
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


levels_rows, fit, signal = trace("levels"), trace("fit"), trace("signal")
levels = levels_rows.pivot(index="session", columns="instrument", values="level")
print(f"run ID: {completed.run_id}")
print(f"run outcome: {completed.outcome}")
print(f"run directory: {run_dir}")

# %% [markdown]
# ## 3. Total return
#
# The strategy works on the log total-return index of each leg (trace `levels`, one record per
# decision and leg): the close with the cash dividends reinvested. The cell plots it against
# the log close, both from 0 at the first session of the period. Look at the two lines: they
# are equal until the first dividend, and the index rises above the close with each dividend
# after it.

# %%
fig_total_return = Figure(figsize=(10, 5), layout="constrained")
for ax, leg in zip(fig_total_return.subplots(2, 1, sharex=True), PAIR, strict=True):
    log_close = np.log(closes[leg].reindex(levels.index))
    ax.plot(levels.index, log_close - log_close.iloc[0], linewidth=0.8, label="log close")
    ax.plot(
        levels.index,
        levels[leg] - levels[leg].iloc[0],
        linewidth=0.8,
        label="log total-return index",
    )
    ax.set_ylabel(leg)
    ax.legend(loc="upper left")
fig_total_return.suptitle("Close vs. total-return index, log, from the period start")
fig_total_return  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 4. Refit
#
# At every **refit** the strategy fits the **hedge ratio** β by OLS of the first leg's level
# on the second's over the last `hedge.lookback` sessions (trace `fit`). The same window gives
# the spread's mean and standard deviation. The figure shows the regression of the refits in
# `REFIT_SESSIONS`: each point is a session of the window, and the line has the refit's β as
# its slope. The vertical distance of a point to its line is the spread minus its mean, and
# the standard deviation of the fit is the spread of these distances. The cell prints the
# refit counts and checks each refit's β and mean against an OLS of its own; set
# `REFIT_SESSIONS` to see other valid refits.

# %%
valid_fits = fit[fit["valid"]]
invalid_fits = fit[~fit["valid"]]
print(f"refits: {len(fit)}, valid {len(valid_fits)}, invalid {len(invalid_fits)}")

LOOKBACK = HEDGE["lookback"]
assert isinstance(LOOKBACK, int)
position = levels.index.get_indexer(pd.Index(valid_fits["session"]))
eligible = valid_fits.loc[position >= LOOKBACK - 1, "session"]
# REFIT_SESSIONS = [eligible.iloc[0], eligible.iloc[len(eligible) // 2], eligible.iloc[-1]]
# By default the first valid refits whose window lies inside the period.
REFIT_SESSIONS = [eligible.iloc[0], eligible.iloc[1], eligible.iloc[2]]

fig_regression = Figure(figsize=(8, 5.5), layout="constrained")
ax = fig_regression.subplots()
largest = 0.0
for i, refit_session in enumerate(REFIT_SESSIONS):
    refit = valid_fits[valid_fits["session"] == refit_session].iloc[0]
    end = int(levels.index.get_indexer(pd.Index([refit_session]))[0])
    assert end >= LOOKBACK - 1, f"the window of {refit_session} reaches before the period"
    window = levels[[FIRST, SECOND]].iloc[end - LOOKBACK + 1 : end + 1].dropna()
    xs, ys = window[SECOND].to_numpy(), window[FIRST].to_numpy()
    slope = float(((xs - xs.mean()) * (ys - ys.mean())).sum() / ((xs - xs.mean()) ** 2).sum())
    intercept = float(ys.mean() - slope * xs.mean())
    for fitted, traced in ((slope, refit["hedge_ratio"]), (intercept, refit["mean"])):
        deviation = abs(fitted - traced) / abs(traced)
        largest = max(largest, deviation)
        assert deviation <= 1e-9, (refit_session, fitted, traced, deviation)
    ax.plot(xs, ys, ".", markersize=3, alpha=0.5, color=f"C{i}")
    ends = np.array([xs.min(), xs.max()])
    ax.plot(
        ends,
        refit["mean"] + refit["hedge_ratio"] * ends,
        color=f"C{i}",
        linewidth=1.5,
        label=f"{refit_session}: β = {refit['hedge_ratio']:.3f}",
    )
ax.set_xlabel(f"{SECOND}, log total-return index")
ax.set_ylabel(f"{FIRST}, log total-return index")
ax.legend(loc="upper left")
fig_regression.suptitle(
    f"Regression of {len(REFIT_SESSIONS)} refits: the last {LOOKBACK} sessions each"
)
print(f"OLS check at {len(REFIT_SESSIONS)} refits, largest relative deviation {largest:.3g}")
fig_regression  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# A refit is invalid, and keeps the previous fit, if its window holds fewer than
# `hedge.min_observations` valid sessions, a leg is constant in it, or the spread's standard
# deviation is 0. The next cell plots β, mean and standard deviation per refit. Look for the
# red marks: they show the invalid refits.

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
fig_refit.suptitle("Fit per refit")
fig_refit  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 5. Spread
#
# The **spread** s is the first leg's level minus β times the second's, under the fit in
# force: that of the last valid refit at or before the decision's session
# (`signal.fit_session`). A refit runs before the decision of its session, so the spread jumps
# where a refit changes β. The cell plots the spread with the fit's mean and a band of
# `ENTRY_Z` standard deviations around it. Under `Z_SCORE` kinds `rolling` and `ewm` the
# entries use the mean and standard deviation of the last sessions instead, so the band shows
# the fit's, not the entry thresholds; under `frozen` it shows the entry thresholds.

# %%
in_force = (
    signal[["session", "fit_session"]]
    .merge(valid_fits.rename(columns={"session": "fit_session"}), on="fit_session")
    .set_index("session")
)
spread = levels[FIRST].reindex(in_force.index) - in_force["hedge_ratio"] * levels[SECOND].reindex(
    in_force.index
)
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
fig_spread.suptitle("Spread under the fit in force")
fig_spread  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 6. z-score and signals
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
# Under `frozen` the mean and standard deviation are those of the fit; under `rolling` and
# `ewm` they are recomputed over the last sessions of the window `Z_SCORE` sets, under `ewm`
# weighted by their age. An active intent keeps the fit of its entry; under `rolling` and
# `ewm` its mean and standard deviation are recomputed at every decision, with the β of that
# fit. The markers show the first `close` row of each intent with its exit reason; an unwind
# sends its `close` again at every decision until the intent book shows the intent closed.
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
# ## 7. One intent in detail
#
# The cell picks the first intent closed by the z-score exit; set `INTENT_ID` to another
# intent ID to see that one. It prints the intent's `open`, its first `close`, its exit reason
# and the leg weights of the `open`: +1 / -β for long spread, -1 / +β for short spread. The
# figure shows the intent's z-score under the fit of its entry, from the `open` to its first
# `close`.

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
print(f"strategy reference: {open_record.strategy_reference}")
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
# ## 8. From intent to order
#
# Sizing turns the leg weights into a **target** quantity per leg (`EqualSize`: the gross
# notional split by the weights). The **proposed order** is the change to the target, and the
# fill comes at the next session's open. The cell prints, per leg of the intent of cell 7, the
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
# ## 9. Outcome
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
# ## 10. Consistency
#
# The cell recomputes the z-score at every `open` from the `open`'s strategy reference in the
# run result (hedge ratio, mean and standard deviation of its decision) and that session's
# levels in the trace. It compares the result with the traced z-score and with the traced mean
# and standard deviation. The relative tolerance allows only another order of the same float
# operations; a real error (swapped legs, the wrong hedge ratio, a stale mean or standard
# deviation) moves z by far more. Look at the printed line: any mismatch stops the cell with
# an assertion, and the line shows the largest relative difference.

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
    first_level = levels.at[row["session"], FIRST]
    second_level = levels.at[row["session"], SECOND]
    spread_at = first_level - reference["hedge_ratio"] * second_level
    z = (spread_at - reference["mean"]) / reference["standard_deviation"]
    assert math.isclose(z, row["z_score"], rel_tol=1e-9, abs_tol=0), (row["intent_id"], z)
    assert (row["mean"], row["standard_deviation"]) == (
        reference["mean"],
        reference["standard_deviation"],
    ), row["intent_id"]
    largest = max(largest, abs(z - row["z_score"]) / abs(row["z_score"]))
print(f"z-score consistent at {len(checked)} opens, largest relative difference {largest:.3g}")

# %% [markdown]
# ## 11. Experiment
#
# Change a parameter in cell 0 and run cells 2 to 10 again, from cell 1 if the pair or the
# period changes. A new parameter gives a new run ID and a new run; the snapshot is reused
# unless the pair or the period changes. Ideas:
#
# - `Z_SCORE = {"kind": "frozen"}`: mean and standard deviation stay those of the fit, and the
#   band of cell 5 shows the entry thresholds (under `rolling` it draws the fit's, not the
#   rolling ones).
# - `EXITS = ()`: no time stop; intents stay open until the spread reverts.
# - `ENTRY_Z = Decimal("2.5")`: fewer, more extreme entries (the `entry_z` of the
#   `z_threshold` entry condition).
# - `PAIR = ("GM", "F")`: the other pair, with its own snapshot.

# %% [markdown]
# ## 12. Caveats
#
# The results are not a basis for decisions and not evidence that the strategy works. They
# come from one run with parameters chosen by trying them in this notebook; tuning them on
# this outcome overfits.
#
# - **Survivorship bias**: the pair was chosen with today's knowledge, from companies still
#   listed.
# - **No cointegration test**: `PairsTrading` runs none, so it trades the spread whether or
#   not it reverts.
# - **Costs**: regulatory fees are set to 0.

# %%
