# %%
"""The trades of the multi-sector run, per sector, per year and per pair.

The notebook runs the run config `demos/sectors_run_config.toml`: `ResidualPairsTrading`
over the 11 sectors of the sectors snapshot, each stock paired only within its own sector.
It then reads the trades of the run and shows where the trade PnL came from: per sector, per
year, per sector and year together, and per pair. The strategy's parameters and their
reasons are in the run config file, not in this notebook.

Open it in Jupyter with jupytext (`# %%` cells), run it as a script
(`python demos/residual_pairs_trading_multi_sector_tutorial.py`), or run it cell by cell in
an IDE, from `demos/` or the repo root. The notebook reads `sectors_run_config.toml` beside
itself; without `__file__` (Jupyter, an IDE console) it looks in the working directory and in
`demos/` below it. The figures appear only in Jupyter; a script run or an IDE console shows
the printed output.

It needs the extras `windtunnel[report]` (matplotlib, pandas) and the snapshot of
`demos/sectors_snapshot.py`, whose ID goes into `demos/sectors_run_config.toml`: the ID in
the file is that of the maintainer's local build, and every build has its own. The run takes
a few minutes, and a second start with unchanged code reports `reproduced` and runs again in
full.

The notebook uses the normal data root. Yahoo data is for personal use only: do not share the
snapshot or the figures. The results are not a basis for decisions; section 6 lists the
caveats.
"""

# %%
# %matplotlib inline

# %%
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import matplotlib
import numpy as np
import pandas as pd
from matplotlib.figure import Figure

from windtunnel.analysis import read_trades
from windtunnel.kernel import RunConfig
from windtunnel.persistence import read_run_result
from windtunnel.run import configure_console_logging, load_run_config, resolve_data_root, run

# %% [markdown]
# ## 0. Parameters
#
# The strategy's parameters, the period and the cost model are in the run config file, with
# a comment on each parameter that says what it does and why it is set as it is. This cell
# holds only what the notebook itself needs: where the file is, and how many pairs the last
# figure shows.

# %%
# The run config file lies beside this notebook. A script run, `runpy` and the test define
# `__file__`; a Jupyter kernel and an IDE console do not, so there the file is looked up in
# the working directory (Jupyter and VS Code start in `demos/`) and in `demos/` below it (a
# PyCharm console starts in the repo root).
if "__file__" in globals():
    RUN_CONFIG_FILE = Path(__file__).resolve().parent / "sectors_run_config.toml"
else:
    _candidates = [
        Path.cwd() / "sectors_run_config.toml",
        Path.cwd() / "demos" / "sectors_run_config.toml",
    ]
    _found = [path for path in _candidates if path.is_file()]
    if not _found:
        raise FileNotFoundError(
            "sectors_run_config.toml: not found at " + " or ".join(str(p) for p in _candidates)
        )
    RUN_CONFIG_FILE = _found[0]
# How many of the best and how many of the worst pairs the last figure shows: a readable
# panel. A run with fewer than twice as many traded pairs would show some pair twice.
TOP_PAIRS = 5

# %% [markdown]
# ## 1. Run config and run
#
# The cell loads the **run config** and runs it. A run config is the complete specification
# of one run: the snapshot, the period, the strategy with its parameters and the cost model.
# The strategy pairs stocks only within a **sector**: a group of stocks with a sector factor
# that explains their common movement.
#
# The printed snapshot ID and strategy ID show which file was loaded. The run takes a few
# minutes, because every refit tests every candidate pair of every sector. A failed run is
# not caught: its traceback is printed once.

# %%
config = load_run_config(RUN_CONFIG_FILE)
(strategy,) = config.strategies
strategy_params: Any = strategy.params
print(f"run config file: {RUN_CONFIG_FILE}")
print(f"snapshot ID: {config.snapshot_id}")
print(f"period: {config.period_start} to {config.period_end}")
print(f"sectors: {len(strategy_params['sectors'])}")
print(f"strategy ID: {strategy.id}")
print(f"eligible instruments: {len(strategy_params['pair_selection']['eligible'])}")
print(f"gross exposure cap: {config.risk_manager.params['max_gross_exposure']}")

data_root = resolve_data_root()
# The console shows WARNING and above, not one line per session. The run log still
# holds the INFO lines.
configure_console_logging(logging.WARNING)
completed = run(config, data_root=data_root.path)
run_dir = completed.run_dir
print(f"run ID: {completed.run_id}")
print(f"run outcome: {completed.outcome}")
print(f"run directory: {run_dir}")

# %% [markdown]
# ## 2. Trades
#
# The cell builds one table with a row per **trade**: one intent with its legs, from its
# first fill to its exit. A trade's **trade PnL** is what the intent earned, net of its
# commission, its dividends and its share of the borrow cost. A trade that is still open
# at the end of the period is an **open trade**: it is valued at the marks of the last
# session.
#
# The pair of a trade is the legs of its passed `open` in the audit trail, the first leg
# first. Its sector is the sector of the run config that holds both legs. The year of a
# trade is the year of its exit session; an open trade has none, so it counts in the year
# of the last session.
#
# The trade PnLs add up to the total net PnL, up to a few cents: each fill's trade value is
# rounded to cents in the cash ledger, and the trades hold the exact amounts.


# %%
def trade_table(run_dir: Path, config: RunConfig) -> pd.DataFrame:
    """One row per trade of the stored run, with its pair, sector and year."""
    result = read_run_result(run_dir)
    (entry,) = config.strategies
    params: Any = entry.params
    sector_of = {
        instrument: str(sector["name"])
        for sector in params["sectors"]
        for instrument in sector["instruments"]
    }
    eligible = list(params["pair_selection"]["eligible"])
    legs_of: dict[tuple[str, str, Any], list[str]] = {}
    for leg in result.tables.audit_legs:
        if leg.weight is not None:
            legs_of.setdefault((leg.strategy_id, leg.intent_id, leg.session), []).append(
                leg.instrument
            )
    pair_of = {
        (record.strategy_id, record.intent_id): sorted(
            legs_of[(record.strategy_id, record.intent_id, record.session)], key=eligible.index
        )
        for record in result.tables.audit_records
        if record.lifecycle.value == "open" and record.fate.value == "passed"
    }
    # The run's last session: at its marks an open trade is valued.
    last_session = max(row.session for row in result.tables.ledger_cash)
    rows = []
    for trade in read_trades(run_dir):
        first_leg, second_leg = pair_of[(trade.strategy_id, trade.intent_id)]
        (sector,) = {sector_of[first_leg], sector_of[second_leg]}
        rows.append(
            {
                "intent_id": trade.intent_id,
                "sector": sector,
                "first_leg": first_leg,
                "second_leg": second_leg,
                "pair": f"{first_leg} / {second_leg}",
                "entry_session": trade.entry_session,
                "exit_session": trade.exit_session,
                "open": trade.open,
                "year": (trade.exit_session or last_session).year,
                "pnl": float(trade.pnl),
            }
        )
    return pd.DataFrame(rows)


def per_group(trades: pd.DataFrame, by: str | list[str]) -> pd.DataFrame:
    """The number of trades and the summed trade PnL per group."""
    grouped = trades.groupby(by)
    return pd.DataFrame({"trades": grouped.size(), "pnl": grouped["pnl"].sum()})


trades = trade_table(run_dir, config)
total_net_pnl = float(completed.performance_metrics.total_net_pnl)
print(f"trades: {len(trades)}, open: {int(trades['open'].sum())}")
print(f"sum of trade PnL: {trades['pnl'].sum():.6f}")
print(f"total net PnL: {total_net_pnl:.6f}")
print(f"difference (fill rounding): {trades['pnl'].sum() - total_net_pnl:.6f}")

# %% [markdown]
# ## 3. Per sector
#
# The cell sums the trade PnL and counts the trades per sector, in the order of the run
# config. The left panel shows the trade PnL, the right one the number of trades. A sector
# with a large PnL and few trades lives off a few outcomes; one with many trades and a small
# PnL pays for its turnover.

# %%
sector_order = [str(sector["name"]) for sector in strategy_params["sectors"]]
per_sector = per_group(trades, "sector")
per_sector = per_sector.reindex([name for name in sector_order if name in per_sector.index])
print(per_sector.round({"pnl": 2}))

fig_sectors = Figure(figsize=(10, 5), layout="constrained")
ax_pnl, ax_count = fig_sectors.subplots(1, 2, sharey=True)
positions = np.arange(len(per_sector))
ax_pnl.barh(positions, per_sector["pnl"])
ax_pnl.set_yticks(positions, labels=list(per_sector.index))
ax_pnl.invert_yaxis()
ax_pnl.axvline(0, color="black", linewidth=0.8)
ax_pnl.set_xlabel("trade PnL (USD)")
ax_count.barh(positions, per_sector["trades"])
ax_count.set_xlabel("number of trades")
fig_sectors.suptitle("Trades per sector")
fig_sectors  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 4. Per year
#
# The first figure shows the same two quantities per year. The second is a heatmap of the
# trade PnL per sector and year: the colour is the trade PnL, diverging around zero. A blank
# cell is a sector without a trade in that year, not a sector with a PnL of zero; a sector
# whose sector factor has no bars before a date takes part only after it.
#
# A trade counts in the year of its exit. The yearly sums are therefore not the yearly change
# of the equity curve: the equity curve also holds the marks of the trades still open at a
# year end.

# %%
per_year = per_group(trades, "year")
print(per_year.round({"pnl": 2}))

fig_years = Figure(figsize=(10, 4), layout="constrained")
ax_pnl, ax_count = fig_years.subplots(1, 2)
positions = np.arange(len(per_year))
ax_pnl.bar(positions, per_year["pnl"])
ax_pnl.set_xticks(positions, labels=[str(year) for year in per_year.index])
ax_pnl.axhline(0, color="black", linewidth=0.8)
ax_pnl.set_ylabel("trade PnL (USD)")
ax_count.bar(positions, per_year["trades"])
ax_count.set_xticks(positions, labels=[str(year) for year in per_year.index])
ax_count.set_ylabel("number of trades")
fig_years.suptitle("Trades per year of exit")
fig_years  # noqa: B018  # the cell's output in Jupyter

sector_year = per_group(trades, ["sector", "year"])["pnl"].unstack("year")
sector_year = sector_year.reindex([name for name in sector_order if name in sector_year.index])
print(f"sector and year cells without a trade: {int(sector_year.isna().sum().sum())}")

fig_sector_year = Figure(figsize=(10, 6), layout="constrained")
ax = fig_sector_year.subplots()
limit = float(np.nanmax(np.abs(sector_year.to_numpy())))
image = ax.imshow(sector_year.to_numpy(), cmap="RdBu", vmin=-limit, vmax=limit, aspect="auto")
ax.set_xticks(np.arange(len(sector_year.columns)), labels=[str(y) for y in sector_year.columns])
ax.set_yticks(np.arange(len(sector_year.index)), labels=list(sector_year.index))
fig_sector_year.colorbar(image, ax=ax, label="trade PnL (USD)")
fig_sector_year.suptitle("Trade PnL per sector and year of exit")
fig_sector_year  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 5. Per pair
#
# The cell sums the trade PnL and counts the trades per traded pair. Most pairs trade once
# or twice, so a bar per pair would be unreadable. The left panel shows every traded pair as
# a dot, the number of its trades against its trade PnL, coloured by sector. The right panel
# shows the `TOP_PAIRS` best and the `TOP_PAIRS` worst pairs by trade PnL.
#
# The printed distribution says how many pairs traded once, twice and so on. A pair with one
# trade is one outcome, not a track record.

# %%
per_pair = per_group(trades, ["pair", "sector"]).reset_index(level="sector")
per_pair = per_pair[["sector", "trades", "pnl"]]
print(f"traded pairs: {len(per_pair)}")
print("pairs by number of trades:", per_pair["trades"].value_counts().sort_index().to_dict())

ranked = per_pair.sort_values("pnl")
extremes = pd.concat([ranked.head(TOP_PAIRS), ranked.tail(TOP_PAIRS)])
# The 20 colours of tab20, the saturated ones first, so that 11 sectors differ.
palette = [*matplotlib.colormaps["tab20"].colors[0::2], *matplotlib.colormaps["tab20"].colors[1::2]]  # type: ignore[attr-defined]  # ListedColormap has `colors`

fig_pairs = Figure(figsize=(12, 5), layout="constrained")
ax_dots, ax_bars = fig_pairs.subplots(1, 2)
for color, sector in zip(palette, per_sector.index, strict=False):
    of_sector = per_pair[per_pair["sector"] == sector]
    ax_dots.scatter(of_sector["trades"], of_sector["pnl"], s=14, color=color, label=sector)
ax_dots.axhline(0, color="black", linewidth=0.8)
ax_dots.set_xlabel("number of trades")
ax_dots.set_ylabel("trade PnL (USD)")
ax_dots.legend(fontsize="x-small", loc="best")
positions = np.arange(len(extremes))
ax_bars.barh(positions, extremes["pnl"])
ax_bars.set_yticks(positions, labels=list(extremes.index), fontsize="small")
ax_bars.axvline(0, color="black", linewidth=0.8)
ax_bars.set_xlabel("trade PnL (USD)")
fig_pairs.suptitle(f"Traded pairs; the {TOP_PAIRS} best and {TOP_PAIRS} worst")
fig_pairs  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 6. Caveats
#
# The results are not a basis for decisions and not evidence that the strategy works. They
# come from one run with parameters fixed in advance. Tuning them on this outcome overfits.
#
# - **Survivorship and look-ahead**: the snapshot's selection of stocks picks companies that
#   are still listed and large at the period end. Both biases typically push the results up.
# - **Static sector membership**: a stock stays in its sector for the whole period.
# - **Few trades per pair**: most pairs have one or two trades, so a pair's PnL says little
#   about the pair.
# - **Year of exit**: a trade counts in the year of its exit, so the yearly bars are not the
#   yearly change of the equity curve.
# - **Costs**: regulatory fees are set to 0.
# - **Hold-out**: the period ends before the hold-out, which stays untouched until the final
#   check of a research question.
