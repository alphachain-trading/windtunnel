# %%
"""How much trading cost can multi-sector residual pairs trading absorb?

**Question.** Does residual pairs trading on the sectors of the base run config earn
enough before trading costs to pay realistic costs, across a grid of plausible run
configs? A single run config with guessed parameters would describe only itself, so
the result is a surface over the grid: no run config is selected and none is called best.

**Metric.** The **breakeven cost** (BE) of a run config is its net PnL at zero commission and
zero slippage (G) divided by its **traded notional** (N), in basis points per unit of
notional traded, one way. It is the largest cost per fill the run config absorbs. These two
names are local to this notebook. N is the sum over the fills of |quantity| times the
reference price, plus |quantity| times the mark of every position still open at the last
session. Internal crosses are no fills and are not counted. Borrow and dividends stay in G,
since they scale with holding time, not with turnover.

**Test.** The cost to beat is c = c_comm + c_slip. c_comm is the commission of the run
config's own fills under the base commission schedule, divided by N; c_slip is a constant
slippage. The null hypothesis is BE <= c. It is rejected for a run config if the one-sided
lower bound of BE, from a circular block bootstrap over calendar months, is above c. The
bound is the lower percentile printed in section 0.

**Data.** The runs come from `breakeven_sweep.py`, which runs every grid point once and
stores the runs in the normal data root. The notebook reads the run index
`breakeven_runs.csv` and the stored runs; it never runs one. The sessions of the hold-out,
which starts on the date printed in section 0, take no part in any run. The hold-out is
reserved: it stays closed for this question and is opened once, together with a follow-up
question on how well the residual and the hedge are estimated, after that question is
pre-registered. One untouched sample then tests both questions, and no look at it comes
before the follow-up's method is fixed (decision D25,
https://github.com/alphachain-trading/windtunnel/issues/386#issuecomment-7915547067).

Run it as a script (`python research/01-breakeven-cost/breakeven_cost.py`) or cell by cell
in an IDE. It reads the index beside itself; without `__file__` it looks in the working
directory and in `research/01-breakeven-cost/` below it.

**Reproduce from the tag `research-01`.** The run index holds the run config IDs of that
commit. A later change to the run config's form changes every run config ID (the key
`hedge.fit_on`, https://github.com/alphachain-trading/windtunnel/issues/413), so on a later
`main` the notebook stops at the check of the run index.
"""

# %%
# %matplotlib inline

# %%
from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from statistics import median
from typing import Any

import numpy as np
import pandas as pd
from matplotlib.figure import Figure

from windtunnel.analysis import read_equity_curve, read_performance_metrics, read_trades
from windtunnel.components.commission import IbkrFixed
from windtunnel.persistence import read_run_result, stored_run_dir
from windtunnel.run import resolve_data_root
from windtunnel.snapshot import read_snapshot

# %% [markdown]
# ## 0. Parameters
#
# The cell finds the folder of this notebook, which holds the run index and the two helper
# modules. It also sets the parameters of the bootstrap and of the cost model.
#
# - `BLOCK`: the block length in months. It keeps the serial dependence of monthly PnL and
#   turnover inside a block.
# - `RESAMPLES`: the number of bootstrap resamples. More resamples make the percentiles
#   stable; section 3 prints how far a lower bound still moves between two seeds.
# - `SEED`: the seed of the one index matrix that all run configs share. Sharing it means the
#   bounds differ only through the run configs' monthly G and N, not through resampling
#   noise. `CHECK_SEED` gives a second matrix to see how much the counts depend on the draw.
# - `SLIPPAGE_BPS`: c_slip, a constant one-way slippage for liquid large caps; it must equal
#   the slippage of the one run with costs. Its derivation belongs to the write-up that
#   accompanies this research, not to this notebook.
# - `C_GRID`: the costs for which the notebook counts the run configs that beat them.
# - `HOLD_OUT_START`: the first session of the hold-out. The notebook stops if a fill or a
#   ledger session of any run reaches it, which proves that the hold-out stayed untouched.

# %%
if "__file__" in globals():
    RESEARCH_DIR = Path(__file__).resolve().parent
else:
    _candidates = [
        Path.cwd() / "breakeven_runs.csv",
        Path.cwd() / "research" / "01-breakeven-cost" / "breakeven_runs.csv",
    ]
    _found = [path.parent for path in _candidates if path.is_file()]
    if not _found:
        raise FileNotFoundError(
            "breakeven_runs.csv: not found at " + " or ".join(str(p) for p in _candidates)
        )
    RESEARCH_DIR = _found[0]
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))

import breakeven_metrics as bm  # the folder is no package; it is on the path from the cell above
import breakeven_sweep as bs

BLOCK = 3
RESAMPLES = 10_000
SEED = 0
CHECK_SEED = 1
SLIPPAGE_BPS = Decimal(bs.SLIPPAGE_BPS)
C_GRID = np.round(np.arange(0.0, 10.0 + 0.05, 0.1), 1)
HOLD_OUT_START = date(2022, 1, 1)
print(f"block {BLOCK} months, {RESAMPLES} resamples, seed {SEED}, check seed {CHECK_SEED}")
print(f"c_slip {SLIPPAGE_BPS} bps one way")
print(f"hold-out starts {HOLD_OUT_START}")
print(f"bootstrap percentiles: lower {bm.LOWER_QUANTILE}, upper {bm.UPPER_QUANTILE}")


def require(condition: bool, message: str) -> None:
    """Stop the notebook with `message` unless `condition` holds."""
    if not condition:
        raise AssertionError(message)


# %% [markdown]
# ## 1. The runs and their checks
#
# The cell reads the run index, recomputes every run config ID from the grid and finds each
# stored run. A run config ID that differs from the grid, a missing run, a second code
# identity, a run that is not reproducible or a session in the hold-out stops the notebook.
#
# The run with costs gets the same checks as the grid runs. The printed lines show the
# snapshot, the period and the number of runs. The per-config table of the next section lists
# the opens that the portfolio construction could not size: a hedge leg whose share of the
# notional is below one share's price. These opens are not traded in any run config and do
# not depend on the order within a session or on costs.

# %%
base = bs.load_base_config()
index = bs.read_index(RESEARCH_DIR / "breakeven_runs.csv")
bs.check_index(index, base)
root = resolve_data_root()
print(f"snapshot ID: {base.snapshot_id}")
print(f"data root: {root.path}")
print(f"runs in the index: {len(index)}")
(strategy,) = base.strategies
strategy_params: Any = strategy.params
sector_of: dict[str, str] = {
    instrument: str(sector["name"])
    for sector in strategy_params["sectors"]
    for instrument in sector["instruments"]
}
sector_names = [str(sector["name"]) for sector in strategy_params["sectors"]]
commission = IbkrFixed(base.commission.params)
# Commission is recomputed in point-in-time units, as Portfolio accounting books it.
split_factors = read_snapshot(root.snapshot_store, base.snapshot_id).split_factors()


@dataclass(frozen=True)
class RunSummary:
    """What the notebook keeps of one stored run."""

    label: str
    point: bs.GridPoint
    run_id: str
    code_identity: str
    reproducible: bool
    first_ledger: date
    last_ledger: date
    last_fill: date
    vetoes: int
    unsizable: int
    opens: int
    g: Decimal
    n: Decimal
    c_commission_bps: Decimal
    months: tuple[str, ...]
    g_m: tuple[Decimal, ...]
    n_m: tuple[Decimal, ...]
    split: bm.PnlSplit
    sector_pnl: dict[str, Decimal]
    sector_n: dict[str, Decimal]


def run_dir_of(row: bs.IndexRow) -> Path:
    """The directory of the stored run of an index row; stop if there is none."""
    run_dir = stored_run_dir(root.runs_dir, row.run_id)
    if run_dir is None:
        raise AssertionError(f"{row.label}: no stored run {row.run_id}")
    return run_dir


def summarize(row: bs.IndexRow, with_sectors: bool) -> RunSummary:
    """Read one stored run and reduce it to its aggregates."""
    run_dir = run_dir_of(row)
    stored = read_run_result(run_dir)
    require(stored.run_config_id == row.run_config_id, f"{row.label}: stored run config ID differs")
    tables = stored.tables
    equity = read_equity_curve(run_dir)
    capital = Decimal(str(base.initial_capital.amount))
    g = read_performance_metrics(run_dir).total_net_pnl
    series = bm.monthly_series(tables, equity, capital)
    n = bm.traded_notional(tables)
    require(sum(series.n, Decimal(0)) == n, f"{row.label}: monthly N does not sum to N")
    require(sum(series.g, Decimal(0)) == g, f"{row.label}: monthly G does not sum to G")
    unsizable, opens = bm.unsizable_opens(tables)
    pnl_by_sector: dict[str, Decimal] = {}
    n_by_sector: dict[str, Decimal] = {}
    if with_sectors:
        pnl_by_sector = bm.sector_pnl(read_trades(run_dir), bm.intent_sectors(tables, sector_of))
        n_by_sector = bm.sector_notional(tables, sector_of)
    code_identity = stored.provenance["code_identity"]
    require(isinstance(code_identity, str), f"{row.label}: no code identity")
    return RunSummary(
        label=row.label,
        point=row.point,
        run_id=row.run_id,
        code_identity=str(code_identity),
        reproducible=stored.reproducible,
        first_ledger=min(r.session for r in tables.ledger_cash),
        last_ledger=bm.last_ledger_session(tables),
        last_fill=max(f.session for f in tables.fills),
        vetoes=bm.vetoes(tables),
        unsizable=unsizable,
        opens=opens,
        g=g,
        n=n,
        c_commission_bps=bm.commission_bps(tables, commission, split_factors),
        months=series.months,
        g_m=series.g,
        n_m=series.n,
        split=bm.pnl_split(tables, g),
        sector_pnl=pnl_by_sector,
        sector_n=n_by_sector,
    )


grid_rows = [row for row in index if row.role == bs.ROLE_GRID]
summaries = [summarize(row, with_sectors=True) for row in grid_rows]
cost_row = next(row for row in index if row.role == bs.ROLE_COST)
cost_summary = summarize(cost_row, with_sectors=False)
checked = [*summaries, cost_summary]
print(f"grid runs read: {len(summaries)}, run with costs read: 1")

require(len({s.code_identity for s in checked}) == 1, "the runs have more than one code identity")
require(all(s.reproducible for s in checked), "a run is not reproducible")
require(
    all(s.first_ledger == bs.PERIOD_START for s in checked),
    "a run does not start at the period start",
)
require(
    all(max(s.last_ledger, s.last_fill) < HOLD_OUT_START for s in checked),
    "a session of the hold-out entered a run",
)
require(all(s.n > 0 for s in checked), "a run has no traded notional")
require(cost_summary.vetoes == 0, "the run with costs has a veto")
print(f"one code identity: {summaries[0].code_identity[:16]}…, all runs reproducible")
print(
    f"first ledger session {summaries[0].first_ledger}; "
    f"last ledger session {max(s.last_ledger for s in checked)}; "
    f"last fill {max(s.last_fill for s in checked)}"
)
print(f"sectors: {len(sector_names)}, traded instruments: {len(sector_of)}")

invalid = [s.label for s in summaries if s.vetoes > 0]
valid = [s for s in summaries if s.vetoes == 0]
print(f"runs with a veto (invalid, excluded): {len(invalid)} {invalid}")
print(f"valid run configs: {len(valid)}")

# %% [markdown]
# ## 2. Breakeven cost per run config
#
# The cell builds one index matrix for the circular block bootstrap and resamples the months
# of every valid run config with it. The ratio of the resampled sums gives BE for each
# resample. The table shows BE, the lower and upper percentile of the resamples, c, N, G and
# the opens per run config, sorted by BE: all opens, those rejected as unsizable and their
# share. The lower percentile is the bound of the test; with the upper one it forms the
# reported interval.
#
# Look at the sign of the lower bound against c, and at whether BE differs more across the
# grid's parameters or across the lookback.

# %%
n_months = len(valid[0].months)
require(all(s.months == valid[0].months for s in valid), "the runs cover different months")
indices = bm.circular_block_indices(np.random.default_rng(SEED), n_months, BLOCK, RESAMPLES)
check_indices = bm.circular_block_indices(
    np.random.default_rng(CHECK_SEED), n_months, BLOCK, RESAMPLES
)
print(f"months per run: {n_months} ({valid[0].months[0]} to {valid[0].months[-1]})")

records = []
for s in valid:
    samples = bm.bootstrap_breakeven(s.g_m, s.n_m, indices)
    check_samples = bm.bootstrap_breakeven(s.g_m, s.n_m, check_indices)
    records.append(
        {
            "label": s.label,
            "BE": float(bm.breakeven_bps(s.g, s.n)),
            "p05": bm.lower_bound(samples),
            "p95": bm.upper_percentile(samples),
            "c": float(s.c_commission_bps + SLIPPAGE_BPS),
            "c_comm": float(s.c_commission_bps),
            "N_million": float(s.n) / 1e6,
            "G": float(s.g),
            "opens": s.opens,
            "unsizable": s.unsizable,
            "unsizable_pct": 100 * s.unsizable / s.opens,
            "p05_check": bm.lower_bound(check_samples),
        }
    )
results = pd.DataFrame(records).sort_values("BE").reset_index(drop=True)
shown = ["label", "BE", "p05", "p95", "c", "N_million", "G", "opens", "unsizable", "unsizable_pct"]
print(
    results[shown]
    .round({"BE": 2, "p05": 2, "p95": 2, "c": 2, "N_million": 2, "G": 0, "unsizable_pct": 2})
    .to_string()
)

# %% [markdown]
# ## 3. How many run configs beat their cost
#
# The first cell counts the run configs whose lower bound is above their own c and prints
# the counts, also under the second seed. The second cell counts, for a common cost c from
# zero up, the run configs whose lower bound is above it. Where the count drops to zero is
# the cost that no run config of the grid absorbs with this confidence.

# %%
k_own = bm.count_above(results["p05"].tolist(), results["c"].tolist())
k_check = bm.count_above(results["p05_check"].tolist(), results["c"].tolist())
print(f"run configs with lower bound above their c: {k_own} of {len(results)}")
print(f"the same under seed {CHECK_SEED}: {k_check} of {len(results)}")
seed_change = (results["p05"] - results["p05_check"]).abs()
print(
    f"change of a lower bound between the seeds: median {seed_change.median():.3f} bps, "
    f"largest {seed_change.max():.3f} bps"
)
print(f"median BE: {results['BE'].median():.2f} bps; median c: {results['c'].median():.2f} bps")
print(f"run configs with BE above their c: {int((results['BE'] > results['c']).sum())}")
print(f"run configs with BE above zero: {int((results['BE'] > 0).sum())}")

# %%
k_curve = [bm.count_above(results["p05"].tolist(), [float(c)] * len(results)) for c in C_GRID]
curve = pd.DataFrame({"c_bps": C_GRID, "k": k_curve})
print(curve[curve["c_bps"].isin(np.arange(0.0, 10.5, 1.0))].to_string(index=False))

# %% [markdown]
# ## 4. Charts
#
# The left chart shows the sorted BE of the run configs with their lower to upper percentile
# interval; the marker is each run config's own c. A run config whose interval's lower end is
# above its marker rejects the null hypothesis. The right chart is the count of run configs
# above a common c, as a step chart.

# %%
fig = Figure(figsize=(12, 5), layout="constrained")
ax_be, ax_k = fig.subplots(1, 2)
positions = np.arange(len(results))
ax_be.errorbar(
    positions,
    results["BE"],
    yerr=[results["BE"] - results["p05"], results["p95"] - results["BE"]],
    fmt="o",
    markersize=3,
    linewidth=0.8,
    label=f"BE with the {bm.LOWER_QUANTILE:.0%} to {bm.UPPER_QUANTILE:.0%} interval",
)
ax_be.plot(positions, results["c"], "x", color="black", markersize=4, label="c of the run config")
ax_be.axhline(0, color="grey", linewidth=0.8)
ax_be.set_xlabel("run configs, sorted by BE")
ax_be.set_ylabel("basis points, one way")
ax_be.legend()
ax_k.step(curve["c_bps"], curve["k"], where="post")
ax_k.set_xlabel("cost c (bps, one way)")
ax_k.set_ylabel("run configs with lower bound above c")
fig.suptitle("Breakeven cost across the grid")
fig  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 5. By factor fit and cointegration filter (post hoc)
#
# This section is post hoc and descriptive. It is not part of the pre-registration, and it
# runs no test. The chart groups the BE of the valid run configs by the factor fit (wls,
# ols) and the cointegration filter (`max_p_value` 1.0, which admits every pair, and 0.05).
# Each dot is one run config; the bar is the group median. The cell prints the medians.

# %%
point_of = {s.label: s.point for s in valid}
groups = [
    (factor_kind, max_p_value)
    for max_p_value in bs.MAX_P_VALUES[::-1]
    for factor_kind in bs.FACTOR_KINDS
]
group_be = {
    group: [
        be
        for label, be in zip(results["label"], results["BE"], strict=True)
        if (point_of[label].factor_kind, point_of[label].max_p_value) == group
    ]
    for group in groups
}
for (factor_kind, max_p_value), values in group_be.items():
    print(
        f"{factor_kind}, max_p_value {max_p_value}: median BE {median(values):.2f} bps "
        f"({len(values)} run configs)"
    )

fig = Figure(figsize=(7, 5), layout="constrained")
ax = fig.subplots()
for position, group in enumerate(groups):
    values = group_be[group]
    ax.plot([position] * len(values), values, "o", markersize=4, alpha=0.6, color="C0")
    ax.hlines(median(values), position - 0.25, position + 0.25, color="black", linewidth=1.5)
ax.axhline(0, color="grey", linewidth=0.8)
ax.set_xticks(range(len(groups)), [f"{f}\nmax_p_value {p}" for f, p in groups])
ax.set_ylabel("BE (basis points, one way)")
ax.set_title("BE by factor fit and cointegration filter (post hoc, descriptive)")
fig  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 6. Check with costs
#
# One reference run config ran a second time with the base commission and a constant
# slippage. Its fills must equal those of the run at zero cost, because costs do not enter
# the decisions. Its net PnL should be G - c * N. The gap has two known parts: the slippage
# that the prediction charges on the positions open at the end, which no fill pays, and the
# difference between the commission at reference prices and at slipped prices. What is left
# is rounding of fill prices and trade values. The cell also splits G into trading PnL,
# borrow and dividends.

# %%
reference_label = bs.REFERENCE.label
zero_summary = next(s for s in summaries if s.label == reference_label)
zero_row = next(row for row in grid_rows if row.label == reference_label)
zero_dir = run_dir_of(zero_row)
cost_dir = run_dir_of(cost_row)
zero_tables = read_run_result(zero_dir).tables
cost_tables = read_run_result(cost_dir).tables
cost_pnl = read_performance_metrics(cost_dir).total_net_pnl
check = bm.cost_check(
    zero_tables, cost_tables, zero_summary.g, cost_pnl, commission, split_factors, SLIPPAGE_BPS
)
print(f"reference run config: {reference_label}")
print(f"same fills (session, instrument, quantity): {check.fills_equal}")
print(f"G {check.g:.2f}, N {check.n:.2f}, terminal N {check.n_terminal:.2f}")
print(f"c_comm {check.c_commission_bps:.4f} bps, c {check.c_bps:.4f} bps")
print(f"G - c * N: {check.predicted:.4f}")
print(f"net PnL of the run with costs: {check.actual:.4f}")
print(f"gap: {check.gap:.4f}")
print(f"  slippage on the final positions: {check.terminal_slippage:.4f}")
print(f"  commission at reference minus at slipped prices: {check.commission_difference:.4f}")
print(f"  residual: {check.residual:.6f} (bound {check.residual_bound:.4f})")
require(check.fills_equal, "the run with costs has other fills than the run at zero cost")
require(abs(check.residual) <= check.residual_bound, "the gap has an unexplained part")
split = zero_summary.split
split_text = (
    f"trading {split.trading:.2f}, borrow {-split.borrow:.2f}, dividends {split.dividends:.2f}"
)
print(f"G split: {split_text}")

# %% [markdown]
# ## 7. Per sector
#
# The table has one row per sector. The pooled BE is the sum of the sector's trade PnL over
# all valid run configs divided by the sum of the sector's traded notional, so run configs
# with more turnover weigh more. The median per-config BE gives every run config the same
# weight. The table has no confidence interval. The printed differences show that the
# sectors add up to the totals: trade PnL differs from G by cents of fill rounding, and the
# sector notionals add up to N.

# %%
rows = []
for name in sector_names:
    pnl = sum((s.sector_pnl.get(name, Decimal(0)) for s in valid), Decimal(0))
    notional = sum((s.sector_n.get(name, Decimal(0)) for s in valid), Decimal(0))
    per_config = [
        float(bm.breakeven_bps(s.sector_pnl.get(name, Decimal(0)), s.sector_n[name]))
        for s in valid
        if s.sector_n.get(name, Decimal(0)) > 0
    ]
    rows.append(
        {
            "sector": name,
            "pooled_BE": float(bm.breakeven_bps(pnl, notional)),
            "median_BE": median(per_config),
            "run_configs": len(per_config),
        }
    )
sector_table = pd.DataFrame(rows)
pnl_difference = sum((sum(s.sector_pnl.values(), Decimal(0)) - s.g for s in valid), Decimal(0))
n_difference = sum((sum(s.sector_n.values(), Decimal(0)) - s.n for s in valid), Decimal(0))
print(f"sum over run configs of (trade PnL of all sectors - G): {pnl_difference:.2f}")
print(f"sum over run configs of (notional of all sectors - N): {n_difference:.2f}")
require(n_difference == 0, "the sector notionals do not add up to N")
print(sector_table.round({"pooled_BE": 2, "median_BE": 2}).to_string(index=False))

# %% [markdown]
# ## 8. Literature
#
# The results are compared with the literature, not replicated. The notebook cites no
# figure from the papers: a number would need its page or table checked against the paper.
# The differences below are those of the studies' published designs, stated from general
# knowledge; they are not checked against the papers here.
#
# - Gatev, Goetzmann and Rouwenhorst (2006). Universe: US stocks, matched by price distance.
#   Period: a long sample that ends long before this one. Formation rule: distance of
#   normalized prices over a formation period. Costs: excess returns, with costs treated as
#   a deduction.
# - Avellaneda and Lee (2010). Universe: US stocks, traded against sector ETFs or principal
#   components. Period: a sample from the late 1990s to the mid 2000s. Formation rule:
#   residuals of a factor model, thresholds on an s-score. Costs: an assumption on the
#   returns.
# - Do and Faff (2010, 2012). Universe: US stocks, as in the distance method. Period: that
#   method's sample, extended to later years. Formation rule: the distance method. Costs: the
#   question is whether profits survive costs, with a cost model that varies over time.
# - This notebook. Universe: the top stocks of each sector of the base run config, paired
#   only within the sector. Period: the in-sample years printed in section 1. Formation rule:
#   residuals against the market and sector factor, a cointegration test per pair,
#   thresholds on a z-score. Costs: a constant one-way slippage plus one broker's commission
#   schedule; the result is the breakeven cost.

# %% [markdown]
# ## 9. Caveats
#
# - The universe consists of stocks still listed when the snapshot was built, so survivors
#   are overrepresented. Findings are comparisons between run configs, not absolute
#   performance claims.
# - The grid is a pre-registered set of plausible run configs, not an optimization. The
#   count of run configs that reject the null hypothesis counts the same sample several
#   times, since the run configs share their stocks and sessions; it is not a count of
#   independent tests.
# - c_slip is a constant for all stocks and sessions. It has no market impact and no
#   dependence on the stock's liquidity or on the opening auction.
# - c_comm counts the commission of fills only. A position still open at the end has no
#   fill, so its closing commission is not in c_comm.
# - Opens that the portfolio construction could not size are not traded; their share
#   is printed in section 2.
# - The in-sample years are the only years used. The hold-out is reserved, for the reason
#   given in the introduction.
# - Deviation from the pre-registration: c_comm was first measured on split-adjusted share
#   counts, which overstate per-share fees before a stock's later splits; the median over
#   the run configs was 2.74 bps. The runs read here charge commission in point-in-time
#   units (https://github.com/alphachain-trading/windtunnel/issues/408); the fills are
#   the same, so only c_comm and c change.
# - Yahoo data is for personal use only: do not share the snapshot or price data. The notebook
#   shows only aggregated results.
