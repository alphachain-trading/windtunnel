# %%
"""Residual pairs trading on one sector: the first realistic run of `ResidualPairsTrading`,
explained step by step. Ten large financial stocks and two factors, Engle-Granger pair
selection at every refit, up to five pairs at once, three entry conditions, a gross exposure
cap that binds, all eight trace kinds, and the QuantStats report.

Open it as a notebook in Jupyter with jupytext (`# %%` cells), or run it as a script
(`python demos/residual_pairs_trading_sector_explained.py`) or cell by cell in an IDE. The
figures appear in Jupyter; a script run or an IDE console shows the printed output only.
Change the parameters in the first code cell and run the cells after it again.

It needs the extras `windtunnel[yfinance]` and `windtunnel[report]`, and network on the
first start. It uses the M5 snapshot of `demos/financials_snapshot.py` (#317): its request
is restated in cell 1 and must stay equal to that demo's, so the snapshot is found, not
built again. It runs the strategy once with the trace kinds `levels`, `fit`, `factor_fit`,
`signal`, `cointegration`, `z_threshold`, `z_reversal` and `cost_filter`, reads them back,
and writes the QuantStats HTML report under `<run dir>/reports/`.

The results are not a basis for decisions and not evidence that the strategy works. The
demo explains how the strategy picks, enters, sizes and limits several pairs at once, not
whether it is good. Every parameter is set in cell 0 before any result and is not tuned
(D1 on #198); the evaluation of the values belongs to #210. Tuning parameters on the
outcome of one run overfits. A first draft for the owner's fine-tuning.

Everything here uses the snapshot's ten stocks; the survivorship bias and the look-ahead of
their selection are stated in cell 1, and they make the results biased, typically upward.

The demo uses the normal data root (ADR 0002, Data root). Its snapshot and its download
cache are kept; Yahoo data stays local and is for personal use only, so do not share the
snapshot or the report. Running it again with unchanged code is a repeat run (ADR 0006,
Repeat runs): it reports `reproduced` and the stored trace kinds are reused. Everything
here uses only the public windtunnel API.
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
# The one cell to change. All values are set up front and stated, not tuned. Their reasons:
#
# - `ELIGIBLE` is the ten stocks of the snapshot in the rank order of its selection rule
#   (D2 on #317). The order fixes each candidate pair's first leg and, under a binding gross
#   cap, which pair is vetoed (cell 6), so it is a stated data choice, not an arbitrary one.
# - `HEDGE` `lookback` 126 and `PAIR_SELECTION` `max_p_value` 0.05: cell 3 gives the reasons
#   (the constraint of #318).
# - `MAX_GROSS_EXPOSURE` 30000 admits three intents of at most `GROSS_NOTIONAL` 10000 each,
#   fewer than the five pairs `max_pairs` allows, so the cap can bind. `MAX_INTENT_GROSS_NOTIONAL`
#   equals `GROSS_NOTIONAL`: a guard that never binds (cell 6).
# - `min_decline` 0 of `z_reversal` asks only for a move toward the mean, the one value with
#   no free threshold. `cost_filter` asks the first-order expected gain to cover the
#   estimated round-trip cost twice (`min_gain_cost_ratio` 2) for a holding period of 30
#   calendar days, about the 21-session time stop.
# - The factor model, the z-score, `ENTRY_Z`, `EXIT_Z` and the exits are those of
#   `demos/residual_pairs_trading_explained.py`, fixed before any result.

# %%
ELIGIBLE = ("BRK-B", "JPM", "V", "MA", "BAC", "WFC", "GS", "MS", "C", "AXP")
FACTORS = ("SPY", "XLF")
HISTORY_START = Session(date(2014, 10, 1))
PERIOD_START = Session(date(2016, 1, 4))
PERIOD_END = Session(date(2025, 12, 31))
FACTOR_MODEL: dict[str, ParamValue] = {
    "kind": "wls",
    "factors": FACTORS,
    "return_type": "log",
    "lookback": 252,
    "min_observations": 200,
    "half_life": 126,
}
MAX_P_VALUE = Decimal("0.05")
PAIR_SELECTION: dict[str, ParamValue] = {
    "kind": "engle_granger",
    "eligible": ELIGIBLE,
    "lags": 1,
    "max_p_value": MAX_P_VALUE,
    "max_pairs": 5,
}
HEDGE: dict[str, ParamValue] = {"kind": "ols", "lookback": 126, "min_observations": 100}
Z_SCORE: dict[str, ParamValue] = {
    "kind": "ewm",
    "lookback": 126,
    "min_observations": 100,
    "half_life": 63,
}
ENTRY_Z = Decimal("2")
ENTRY_CONDITIONS: tuple[ParamValue, ...] = (
    {"kind": "z_threshold", "entry_z": ENTRY_Z},
    {"kind": "z_reversal", "min_decline": Decimal("0")},
    {"kind": "cost_filter", "min_gain_cost_ratio": Decimal("2"), "expected_holding_days": 30},
)
EXIT_Z = Decimal("0")
EXITS: tuple[ParamValue, ...] = ({"kind": "time_stop", "sessions": 21, "cooldown": "until_refit"},)
GROSS_NOTIONAL = "10000"
MAX_GROSS_EXPOSURE = "30000"
MAX_INTENT_GROSS_NOTIONAL = "10000"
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

SERIES = (*ELIGIBLE, *FACTORS)
INSTRUMENTS = tuple(Instrument(name) for name in SERIES)
# The candidate pairs in the order of the strategy's records: lexicographic in `ELIGIBLE`
# order, the earlier instrument the first leg (D4 on #318, D9 on #319).
CANDIDATES = list(combinations(ELIGIBLE, 2))
CANDIDATE_INDEX = {pair: index for index, pair in enumerate(CANDIDATES)}
# The key of a decision of one candidate pair, in every trace kind of the pair.
DECISION = ["session", "first_leg", "second_leg"]

# %% [markdown]
# ## 1. Snapshot
#
# The M5 snapshot of #317: the ten largest holdings of XLF with the filing's asset category
# `EC` (equity common) at 2025-12-31, SPY as the market and XLF as the sector factor, on
# the XNYS calendar, from 2014-10-01 to 2025-12-31. `demos/financials_snapshot.py` builds it
# and states the selection rule; this request equals its request, so the snapshot is
# found and reused. The history holds 317 sessions up to and including the period start
# (printed below),
# counted as in ADR 0005 and the glossary's Minimum history, and the strategy's minimum
# history is max(200 + 1, 100, 100) = 201, so the first refit of the period can be valid
# (D3 on #317).
#
# Two selection biases, accepted for M5, make the results biased, typically upward (Brown,
# Goetzmann, Ibbotson and Ross (1992), "Survivorship bias in performance studies", Review
# of Financial Studies 5(4)):
#
# - Survivorship: only companies still listed at the period end can be chosen. Financials
#   that failed or were acquired during the period cannot be in a list drawn at the end
#   (an open point of ADR 0002).
# - Look-ahead in the selection: ranking by size at the period end picks the companies that
#   grew most over the period, which was not known at its start (D5 on #317).
#
# XLF as the sector factor has limits for these stocks: they are its ten largest holdings, so
# a large part of the factor is the stocks themselves and their XLF loadings are inflated;
# its composition changes within the period (real estate left in 2016, V and MA joined with
# the 2023 GICS change); and Yahoo records its real-estate distribution as a split. The
# listing and the calendar are as in `demos/financials_snapshot.py` (D7 on #198, D1 and D4
# on #185). The factors are required instruments of the strategy and are never traded.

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
        linewidth=0.8,
        linestyle="--" if name in FACTORS else "-",
        label=name,
    )
ax.set_yscale("log")
ax.set_ylabel("close / first close (log scale)")
ax.legend(loc="upper left", ncols=3, fontsize="small")
fig_closes.suptitle("Normalised closes (split-adjusted); the factors (dashed) are not traded")
fig_closes  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 2. Run
#
# One run of `ResidualPairsTrading` with the trace selection of cell 0. At the last session
# of every ISO week the strategy refits: the factor model of every eligible instrument, then
# the pair selection and the hedge of every selected pair. A second start with unchanged
# code reports `reproduced` and reuses the stored trace kinds.
#
# The run takes some tens of seconds: every refit tests all candidate pairs.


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


# The console shows WARNING and above, not one line per session. The logger's level stays
# INFO, set explicitly because `configure_console_logging(WARNING)` would lower it to
# WARNING if unset: the run log keeps the INFO lines.
logging.getLogger("windtunnel").setLevel(logging.INFO)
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
# At every refit the strategy tests all candidate pairs: C(10, 2) = 45, in lexicographic
# order of `ELIGIBLE`, the earlier instrument the first leg (trace `cointegration`, one
# record per refit and candidate pair). A pair passes if the Engle-Granger p-value of the
# test on its levels (`lags` 1) is at most `max_p_value`; the `max_pairs` passing pairs with
# the lowest p-values are selected (D1 on #319). Without a selected pair a refit adopts an
# empty selection: no `open` until a later refit selects a pair, while active intents still
# exit.
#
# What the numbers of the `ResidualPairsTrading` docstring (#318) say about the values
# chosen here:
#
# - Power of the test at `hedge.lookback` (spread half-life 2 sessions, `lags` 1, p ≤ 0.05):
#   0.53 at 63 levels, 0.98 at 126 and 1.00 at 253. At half-life 10: 0.10, 0.17 and 0.52.
#   So 63 has little power even for fast reversion, and `lookback` 126 is the shortest
#   window with high power at half-life 2. 253, the bound of `factor_model.lookback` + 1 (D9
#   on #212), has more power, but the measured size is highest there, and the level fit,
#   which the strategy also trades, would span a whole year.
# - Measured size under the null: 0.059 to 0.075 (OLS factor fit, 63 or 253 levels), up to
#   0.12 (WLS, half-life 126, 253 levels). The size at 126 levels under WLS, the setting
#   here, is not measured.
# - With 45 independent null pairs at 0.05, P(at least one false pass) is about 0.90, and
#   the expected number of false passes is 2.25 per refit, whatever the dependence between
#   the tests. At the measured sizes P(at least one) is about 0.935 to 0.997.
# - A Bonferroni threshold 0.05/45 ≈ 0.0011 would cut false passes, but its size is not
#   measured, and it would select a pair at few refits, which shows little of "several
#   pairs at once". It is the first idea of cell 9.
#
# So a selected pair is no evidence of cointegration: the 0.05 here is the one threshold at
# which size and power are measured, and the conventional level of the test (Engle and
# Granger 1987). The share of tests with p ≤ `max_p_value` below, against the nominal 0.05,
# shows how often the test passes in this data. #210 evaluates these values.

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
print(f"share of tests with p <= {MAX_P_VALUE}: {len(passes) / len(tested):.3f} (nominal 0.05)")
print(f"passing pairs per refit, mean: {per_refit['passing'].mean():.2f}")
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
# The entry decision of a candidate pair without an active intent on it is the AND of three
# entry conditions, all evaluated at every decision (no short-circuit), each with its own
# trace kind:
#
# - `z_threshold`: |z| at or beyond `entry_z`, opening long spread below the mean and short
#   above it.
# - `z_reversal`: the z-score moved toward the mean on the side being opened, by more than
#   `min_decline`, since the previous calendar session. The decline is
#   `sign(z) · (z_prev - z)` (D11 on #304): a crossing of the mean has a negative decline
#   and fails, and `min_decline` 0 only asks for a move toward the mean.
# - `cost_filter` (D3 on #297): the expected gain, the spread's distance from its mean
#   times the intent's gross notional over (1 + |β|), as if it reverted fully to the mean,
#   must exceed `min_gain_cost_ratio` times the estimated round-trip cost of the intent
#   (commission, slippage and borrow for `expected_holding_days`). An estimate that cannot
#   be sized fails (D10 on #297): `EqualSize` refuses a leg that rounds to zero shares,
#   and its reason is recorded as `unsizable_reason`.
#
# A priori, for an intent of 10000 gross notional: commission 4 x 1.00 minimum, slippage
# 2 bps x 20000 traded = 4.00, borrow 0.003 x 5000 x 30/360 = 1.25 (a short leg of 5000, that
# is at |β| = 1), so about 9.25 in all; with `min_gain_cost_ratio` 2 the filter passes if
# the gain exceeds about 18.50. Whether the filter binds through the ratio or through sizing
# is read off the counts below.
#
# The records of the three kinds are joined on (`session`, `first_leg`, `second_leg`), never by
# row position. The values were set up front; #210 sweeps them.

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
failed_at_threshold = (
    (~gate[["z_reversal", "cost_filter"]]).sum().rename("failed at a z_threshold pass")
)
summary = pd.DataFrame(
    {"evaluations": condition_passed.count(), "passes": condition_passed.sum()}
).assign(failed_at_threshold=failed_at_threshold)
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
        "gain_cost_ratio": cost_filter.loc[gate.index, "gain_cost_ratio"],
    }
)
print(at_gate.describe().to_string())

fig_conditions = Figure(figsize=(10, 4), layout="constrained")
ax_decline, ax_ratio = fig_conditions.subplots(1, 2)
ax_decline.hist(at_gate["decline"].dropna(), bins=50)
ax_decline.axvline(0.0, color="black", linewidth=0.6, linestyle="--")
ax_decline.set_xlabel("z_reversal decline at a z_threshold pass")
ratio = at_gate["gain_cost_ratio"].dropna()
ax_ratio.hist(np.log10(ratio[ratio > 0]), bins=50)
ax_ratio.axvline(math.log10(2), color="black", linewidth=0.6, linestyle="--")
ax_ratio.set_xlabel("log10 of the cost_filter gain_cost_ratio at a z_threshold pass")
fig_conditions.suptitle("Entry conditions at the decisions where z_threshold passed")
fig_conditions  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 5. Several intents at once
#
# Since D4 on #319 only an active intent on the same pair blocks a new entry on it, so
# intents on different pairs are open at the same time, and pairs may share an instrument
# (D10 on #319). The cell reads the audit trail: an intent is active from the session of
# its passed `open` up to, but not including, the session of its first `close`. The gross
# exposure per session comes from the ledger's positions: the sum of |quantity| x mark
# price, against `MAX_GROSS_EXPOSURE`.
#
# The gross exposure can exceed the cap although the risk manager vetoes, in two ways. The
# cap checks the `open`s of a decision at that decision's closes, and fills come at the next
# open, so prices move between the check and the fill and between decisions. And a `close` or
# reducing update is never reviewed: when it nets against another intent's position in the
# same instrument, it can raise the gross exposure above the cap at the decision itself, and
# every `open` that would leave it above the cap is vetoed until a close or a price move
# brings it down (D3 and D16 on #320).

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
# `ExposureLimits` is the risk manager, with two caps and no other limit: the gross exposure
# of the whole portfolio after the record (`max_gross_exposure`) and the gross notional of
# one intent (`max_intent_gross_notional`). A vetoed `open` is recorded with its reason and
# the strategy gets the feedback; nothing is ordered.
#
# > Records are checked greedily in processing order, each against the positions after
# > everything passed before it. Under a binding `ExposureLimits` cap, the order of
# > `eligible` in the run config decides which pair is vetoed, not the signal strength:
# > the pairs of a decision are processed in candidate-pair order (D9 on #319).
#
# In detail (`ExposureLimits.review`): the closes and reductions of the decision, which need
# no decision, are applied to the positions first, whatever their order; only the records
# that need a decision, the `open`s here, are checked one after the other in processing
# order, each against the positions so far plus every record passed before it.
#
# The first table lists every vetoed `open`: session, pair, candidate index, |z| at the
# decision (trace `signal`) and the reason. The second holds the sessions where an `open`
# passed and another was vetoed, with the candidate indexes in processing order. The
# figure draws |z| of each of their records against its candidate index. The tables show
# |z| next to each row, so a stronger signal later in `ELIGIBLE` order can be the one
# vetoed.
#
# That a pair is vetoed after another passed does not mean every later pair is: intents
# differ in size, and closes and reducing updates net against other intents' positions,
# so a later, smaller record can still pass. The counts below are read off this run.
#
# `max_intent_gross_notional` equals `gross_notional` and never binds: `EqualSize` rounds
# toward zero, so an intent's gross notional at decision closes is at most `gross_notional`,
# and equality passes. It is a guard, not a limit that shapes this run.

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
# The exit reasons of the closed intents (the first `close` row of each), the intent PnL
# of every closed intent (realized PnL minus commission) coloured by pair, the equity
# curve, and the QuantStats HTML report of the run (no benchmark, risk-free rate 0).
# Opening the report fetches the favicon of the QuantStats template from `qtpylib.io`.
#
# The results are not a basis for decisions. They come from one run on a biased snapshot
# with parameters fixed in advance; they do not show that the strategy works, and nothing
# here is tuned on them.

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
# The z-score at every `open`, vetoed ones included, follows from the `open`'s strategy
# reference in the run result (hedge ratio, mean and standard deviation of its decision)
# and that session's cumulative residual returns of the intent's two legs in the trace
# `levels`. The cell recomputes it and compares it with the traced one. The relative
# tolerance 1e-9 allows another order of the same float operations; a real error (swapped
# legs, the wrong hedge ratio, a stale mean or standard deviation) moves z by far more
# (D23 on #220). The cell also compares the constants and loadings of the reference with
# the trace `factor_fit` of its refit session.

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
# Change a parameter in cell 0 and run cells 2 to 8 again, from cell 1 if the instruments
# or the period change. A new parameter gives a new run ID and a new run; the snapshot is
# reused unless the instruments or the period change. Ideas:
#
# - `MAX_P_VALUE = Decimal("0.0011")`, the Bonferroni
#   threshold 0.05/45: far fewer pairs pass, so far fewer opens and vetoes (cell 3).
# - `MAX_GROSS_EXPOSURE = "50000"`: the cap admits all five pairs at once; look at cell 6.
# - `ELIGIBLE` in another order: the first leg of a pair and the veto order change (D2 on
#   #320). The instruments of the snapshot are unchanged.
# - `min_decline` 0.1 in `ENTRY_CONDITIONS`: only a clear move toward the mean passes.
# - Without the `z_reversal` entry condition: remove it from `ENTRY_CONDITIONS` and from
#   `TRACE`, and cell 4 then needs its kind removed too.
#
# The results are not a basis for decisions; tuning parameters on the outcome overfits.
# #210 evaluates the values.

# %%
