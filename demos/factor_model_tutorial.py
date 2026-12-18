# %%
"""The factor model, step by step: how the residual returns of one stock are created, and how
they behave.

The notebook explains the factor model of `ResidualPairsTrading` in pictures: each stock's
return is split into a constant, the parts of the market and the sector, and a residual
return. It is not a strategy: no pairs, signals or trades.

Open it in Jupyter with jupytext (`# %%` cells), run it as a script
(`python demos/factor_model_tutorial.py`), or run it cell by cell in an IDE. The figures
appear only in Jupyter; a script run or an IDE console shows the printed output. To
experiment, change a parameter in cell 0 and run everything again.

It needs the extras `windtunnel[yfinance]` and `windtunnel[report]`, and network on the
first start. It builds a snapshot of the banks and the two factors from yfinance once and
reuses it on later starts. Yahoo data stays local and is for personal use only. The request
names the XNYS calendar, whose sessions fit every ticker of the request (see
`demos/yfinance_snapshot.py`). Section 13 lists the caveats. Everything here uses only the
public windtunnel API.
"""

# %%
# %matplotlib inline

# %%
from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from itertools import pairwise

import numpy as np
import pandas as pd
from matplotlib.axes import Axes
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.figure import Figure
from numpy.typing import NDArray

from windtunnel import engine
from windtunnel.components import (
    FactorModelFit,
    decay_weights,
    equal_weights,
    fit_factor_model,
    log_returns,
    residual_returns,
    total_return_index,
)
from windtunnel.importers import build_yfinance_snapshot
from windtunnel.kernel import Instrument, RefitSchedule, Session
from windtunnel.run import resolve_data_root
from windtunnel.snapshot import SnapshotRequest, YfinanceParameters, find_snapshot, read_snapshot

# %% [markdown]
# ## 0. Parameters
#
# The cell to change; cell 4 has one more parameter, the day it shows. The comment above each
# parameter says what it does and why it is set as it is. `INSTRUMENT` is one of `BANKS`.

# %%
# ---- Stocks and factors ------------------------------------------------------------------
# The stock whose returns the cells split into parts.
INSTRUMENT = "PNC"
# The stocks of cell 11, which compares the loadings of several banks over the years.
BANKS = ("JPM", "BAC", "WFC", "C", "GS", "MS", "USB", "PNC")
# The market and the sector factor; the model regresses a stock on both.
MARKET, SECTOR = "SPY", "XLF"

# ---- Period ------------------------------------------------------------------------------
# The dates of the snapshot; the returns of all cells come from it.
PERIOD_START = Session(date(2014, 10, 1))
PERIOD_END = Session(date(2025, 12, 31))

# ---- The fit -----------------------------------------------------------------------------
# The fit is that of the factor model of `ResidualPairsTrading`; the sector tutorial,
# `demos/residual_pairs_trading_sector_tutorial.py`, sets the same values.
# The number of returns a fit uses: a year of sessions.
LOOKBACK = 252
# The fewest valid returns a fit needs: nearly the whole window.
MIN_OBSERVATIONS = 250
# The decay half-life in sessions: a return's weight halves every `HALF_LIFE` sessions back.
# None: every return counts the same (the OLS option of `ResidualPairsTrading`).
HALF_LIFE: int | None = 126

# ---- The refits shown --------------------------------------------------------------------
# The refits of cells 6 and 7, chosen by the calendar before any result.
FAR_APART = (date(2017, 12, 29), date(2021, 12, 31), date(2024, 12, 31))
ADJACENT = {
    "Calm": (date(2017, 5, 31), date(2017, 6, 30)),
    "Covid": (date(2020, 2, 28), date(2020, 3, 31)),
}
# The refit that cells 2 to 5 show: one of the far-apart refits, chosen by the calendar
# before any result.
SHOWN = FAR_APART[-1]

# %% [markdown]
# The cell loads the snapshot, builds the total-return index of all instruments, and defines
# the helpers that the cells below use: `window_of` (the returns a fit uses), `fit` and
# `model_of`. It prints the snapshot ID.

# %%
data_root = resolve_data_root()
data_root.snapshot_store.mkdir(exist_ok=True)
SERIES = (*BANKS, MARKET, SECTOR)
INSTRUMENTS = tuple(Instrument(name) for name in SERIES)
request = SnapshotRequest(
    instruments=INSTRUMENTS,
    period_start=PERIOD_START,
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
market_data = engine.load_market_data(snapshot, INSTRUMENTS, PERIOD_START, PERIOD_END)
SESSIONS = market_data.sessions
# The total-return index: the close with the dividends reinvested, a row per session.
index = total_return_index(engine.data_view(market_data, PERIOD_END), INSTRUMENTS)
print(f"snapshot ID: {snapshot_id}")


def returns_between(name: str, first_row: int, last_row: int) -> pd.DataFrame:
    """The log returns of a bank, the market and the sector between the valid sessions of
    these rows of `index`, with the age of each in sessions at the last row."""
    columns = [name, MARKET, SECTOR]
    block = index[first_row : last_row + 1, [SERIES.index(c) for c in columns]]
    returns, ends = log_returns(block, np.all(block > 0, axis=1))
    frame = pd.DataFrame(returns, [SESSIONS[first_row + e] for e in ends], columns)
    frame["age"] = last_row - first_row - ends
    return frame


def window_of(refit: date, name: str = INSTRUMENT) -> pd.DataFrame:
    """The returns a fit at this session uses: the last `LOOKBACK`, or all there are."""
    row = SESSIONS.index(Session(refit))
    return returns_between(name, max(row - LOOKBACK, 0), row)


def fit(window: pd.DataFrame, y: str, x: Sequence[str]) -> FactorModelFit:
    """The weighted regression of one column of a window on others."""
    if HALF_LIFE is None:
        weights = equal_weights(len(window))
    else:
        weights = decay_weights(window["age"].to_numpy(), HALF_LIFE)
    result = fit_factor_model(
        window[[y]].to_numpy(),
        window[list(x)].to_numpy(),
        weights,
        MIN_OBSERVATIONS,
    )
    if result is None:
        raise ValueError(f"no valid fit of {y} on {x} at {window.index[-1]}")
    return result


def model_of(window: pd.DataFrame) -> FactorModelFit:
    """The factor model: the bank (the first column) on market and sector."""
    return fit(window, str(window.columns[0]), (MARKET, SECTOR))


window = window_of(SHOWN)
model = model_of(window)

# %% [markdown]
# ## 1. What moves the stock?
#
# The cell plots the total return of the stock (`INSTRUMENT`), the market and the sector from
# the first session of the period, in percent. Bank stocks move with the whole market
# (`MARKET`) and with the other financial stocks (`SECTOR`). Look at how closely the three
# lines move together. The factor model asks how much of the stock's daily return the two
# factors explain, and what is left.
#
# [Exchange-traded fund](https://en.wikipedia.org/wiki/Exchange-traded_fund) ·
# [total return](https://en.wikipedia.org/wiki/Total_return)

# %%
fig_prices = Figure(figsize=(10, 4), layout="constrained")
ax = fig_prices.subplots()
for name in (INSTRUMENT, MARKET, SECTOR):
    level = pd.Series(index[:, SERIES.index(name)], SESSIONS).dropna()
    ax.plot(level.index, 100 * (level / level.iloc[0] - 1), linewidth=0.8, label=name)
ax.set_ylabel("total return, %")
ax.legend()
fig_prices  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 2. How much is market, how much is sector?
#
# The cell fits the model of the refit `SHOWN`, draws five panels (one dot per day, from red
# for the oldest to green for the newest, bigger if it counts more, see cell 3) and prints the
# model's constant, loadings, standard errors and R². Panels 1 to 3 compare two returns at a
# time; panels 4 and 5 take one factor's part out of both axes, and their slopes are the
# model's loadings. A dot's distance to the line in panels 4 and 5 is its **residual return**,
# what both factors together leave unexplained. Compare the loading on `MARKET` with its slope
# in panel 2, which the legend gives: the difference is the market move that `SECTOR` already
# carries. The R² in the legends of panels 4 and 5 is the partial one, so it differs from the
# printed R².
#
# [Linear regression](https://en.wikipedia.org/wiki/Linear_regression) ·
# [partial regression plot](https://en.wikipedia.org/wiki/Partial_regression_plot)


# %%
# A label such as "<stock> | XLF" reads "given XLF". Panels 4 and 5 have their own x-range, since
# a factor's returns are smaller once the other is taken out; the partial R² is what the factor
# adds once the other is taken out.

# The x and y of a panel's dots.
type Points = tuple[NDArray[np.float64], NDArray[np.float64]]


def panel_points(window: pd.DataFrame, coordinates: pd.DataFrame) -> list[Points]:
    """The x and y of the window's returns in the five panels. In panels 4 and 5 the other
    factor is taken out as the window `coordinates` fits it."""
    name = str(window.columns[0])

    def without(y: str, x: str) -> NDArray[np.float64]:
        part = fit(coordinates, y, (x,))
        values = residual_returns(
            window[[y]].to_numpy(), window[[x]].to_numpy(), part.constants, part.loadings
        )
        return values[:, 0]

    columns = {c: window[c].to_numpy() for c in (name, MARKET, SECTOR)}
    return [
        (columns[MARKET], columns[SECTOR]),
        (columns[MARKET], columns[name]),
        (columns[SECTOR], columns[name]),
        (without(MARKET, SECTOR), without(name, SECTOR)),
        (without(SECTOR, MARKET), without(name, MARKET)),
    ]


def panel_slopes(window: pd.DataFrame) -> list[float]:
    """The slopes of the five panels."""
    name, model = str(window.columns[0]), model_of(window)
    simple = [
        float(fit(window, y, (x,)).loadings[0, 0])
        for y, x in ((SECTOR, MARKET), (name, MARKET), (name, SECTOR))
    ]
    return [*simple, float(model.loadings[0, 0]), float(model.loadings[0, 1])]


def panel_axes(figure: Figure) -> list[Axes]:
    """Five labelled axes. Panels 1 to 3 share one x-range; 4 and 5, whose factor returns are
    smaller once the other factor is taken out, each have their own."""
    axes = list(figure.subplots(2, 3).flat)
    axes[-1].remove()
    for ax in axes[1:3]:
        ax.sharex(axes[0])
    labels = (
        (MARKET, SECTOR),
        (MARKET, INSTRUMENT),
        (SECTOR, INSTRUMENT),
        (f"{MARKET} | {SECTOR}", f"{INSTRUMENT} | {SECTOR}"),
        (f"{SECTOR} | {MARKET}", f"{INSTRUMENT} | {MARKET}"),
    )
    for number, (ax, (x, y)) in enumerate(zip(axes, labels, strict=False), start=1):
        ax.set(title=f"{number}: {y} on {x}", xlabel=f"{x}, %", ylabel=f"{y}, %")
        ax.tick_params(labelbottom=True)
    return axes[:5]


def draw_line(
    ax: Axes,
    points: Points,
    weights: NDArray[np.float64],
    slope: float,
    color: str,
    label: str,
    note: str = "",
    fontsize: float | str = "small",
) -> None:
    """A fit's line: its slope through the weighted mean of its points, as any fitted line."""
    x, y = (100 * float(np.average(values, weights=weights)) for values in points)
    ax.axline((x, y), slope=slope, color=color, linewidth=1.2, label=f"{label}{slope:.2f}{note}")
    ax.legend(loc="upper left", fontsize=fontsize)


def draw_points(
    ax: Axes,
    points: Points,
    weights: NDArray[np.float64],
    color: str | NDArray[np.float64],
    marker: str,
) -> None:
    """Size and opacity show the weight."""
    x, y = points
    ax.scatter(
        100 * x,
        100 * y,
        s=(20 if marker == "x" else 8) + 26 * weights,
        alpha=(0.5 if marker == "x" else 0.15) + 0.5 * weights,  # type: ignore[arg-type]  # an array is allowed
        color=color,
        marker=marker,
        linewidths=1 if marker == "x" else 0,
    )


def line_r_squared(points: Points, weights: NDArray[np.float64]) -> float:
    """The R² of a panel's line: the squared weighted correlation of its points."""
    covariance = np.cov(*points, aweights=weights)
    return float(covariance[0, 1] ** 2 / (covariance[0, 0] * covariance[1, 1]))


slopes = panel_slopes(window)
points = panel_points(window, window)
fig_panels = Figure(figsize=(12, 7), layout="constrained")
# One color per day, by age: red is the oldest, green the newest.
red_to_green = LinearSegmentedColormap.from_list("age", ["red", "gold", "green"])
age_colors = red_to_green(1 - window["age"].to_numpy() / window["age"].max())
for ax, at, slope in zip(panel_axes(fig_panels), points, slopes, strict=True):
    draw_points(ax, at, model.weights, age_colors, "o")
    note = f", R²={line_r_squared(at, model.weights):.2f}"
    draw_line(ax, at, model.weights, slope, "black", "slope ", note, fontsize=6.7)
fig_panels.suptitle(f"{INSTRUMENT}, fit of {SHOWN}")
print(
    pd.DataFrame(
        {
            "estimate": [model.constants[0], *model.loadings[0]],
            "standard error": [
                model.constant_standard_errors[0],
                *model.loading_standard_errors[0],
            ],
        },
        index=["constant", f"loading on {MARKET}", f"loading on {SECTOR}"],
    ).to_string(float_format="{:.4f}".format)
)
print(f"R²: {model.r_squared[0]:.2f}")
fig_panels  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 3. Which days count?
#
# The cell plots the weight of each day of the window by its age and prints the number of
# returns and n_eff. A day's weight halves every `HALF_LIFE` sessions, so recent days count
# more. The fit uses `LOOKBACK` returns, but is only about as precise as one on n_eff equally
# weighted returns. Look at how far n_eff lies below the number of returns. With
# `HALF_LIFE = None` in cell 0, every day counts the same.
#
# [Exponential decay](https://en.wikipedia.org/wiki/Exponential_decay) ·
# [effective sample size](https://en.wikipedia.org/wiki/Effective_sample_size)

# %%
fig_weights = Figure(figsize=(8, 3), layout="constrained")
ax = fig_weights.subplots()
ax.fill_between(window["age"], model.weights, alpha=0.4)
ax.set(xlabel="age in sessions", ylabel="weight", ylim=(0, 1.05))
print(f"returns: {len(window)}, n_eff: {model.effective_sample_size:.0f}")
fig_weights  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 4. What is left over?
#
# The cell splits the returns of the window into their parts for every day: the constant, the
# part of each factor and the residual return. It defines `show_day` and shows nothing yet;
# the next cell does.

# %%
parts = pd.DataFrame(
    {
        "constant": model.constants[0],
        MARKET: model.loadings[0, 0] * window[MARKET],
        SECTOR: model.loadings[0, 1] * window[SECTOR],
        "residual return": model.residual_returns[:, 0],
    },
    index=window.index,
)
model_residual_returns = parts["residual return"]
cumulative = model_residual_returns.cumsum()
colors = ["tab:gray", "tab:orange", "tab:green", "tab:red"]
# The parts are the stock's, not the ETFs' own returns.
part_names = {MARKET: f"{MARKET} part", SECTOR: f"{SECTOR} part"}


def show_day(day: int | None) -> Figure:
    """One day's return in three pictures, and its parts as a printed table. The day is its
    index in the window, `row` below; None is the day with the largest residual return."""
    last = len(window) - 1
    row = int(np.argmax(np.abs(model_residual_returns))) if day is None else day
    if not 0 <= row <= last:
        raise ValueError(
            f"no day {row}: the window has 0 ({window.index[0]}) to {last} ({window.index[-1]})"
        )
    figure = Figure(figsize=(12, 4), layout="constrained")
    ax_bars, ax_line, ax_step = figure.subplots(1, 3)
    split = 100 * parts.iloc[row]
    ax_bars.bar(split.index, split, bottom=split.cumsum() - split, color=colors)
    ax_bars.bar([INSTRUMENT], [float(split.sum())], color="tab:blue")
    bars = {**split.rename(part_names), INSTRUMENT: split.sum()}
    ax_bars.set_xticks(
        range(len(bars)),
        [f"{name.replace(' ', '\n')}\n{value:+.2f}" for name, value in bars.items()],
    )
    ax_bars.axhline(0, color="black", linewidth=0.6)
    ax_bars.set(title=f"{INSTRUMENT} on {window.index[row]} (day {row})", ylabel="%")
    x_5, y_5 = points[4]
    draw_points(ax_line, points[4], model.weights, age_colors, "o")
    draw_line(ax_line, points[4], model.weights, slopes[4], "black", "slope ")
    of_day = model_residual_returns.iloc[row]
    line_at_day = y_5[row] - of_day
    ax_line.plot([100 * x_5[row]] * 2, [100 * line_at_day, 100 * y_5[row]], "-", color="tab:red")
    ax_line.set(title="its distance to the line", xlabel=f"{SECTOR} | {MARKET}, %")
    ax_step.plot(cumulative.index, 100 * cumulative, linewidth=0.8)
    step = [cumulative.iloc[row] - of_day, cumulative.iloc[row]]
    ax_step.plot(
        [cumulative.index[row]] * 2, [100 * level for level in step], color="tab:red", linewidth=2.5
    )
    ax_step.set(title="its step in the cumulative residual return", ylabel="%")
    ax_step.tick_params(axis="x", rotation=30)
    own = 100 * window.iloc[row][[MARKET, SECTOR]]
    print(
        pd.DataFrame({"part": split, "own return": own}, index=split.index).to_string(
            float_format="{:+.2f} %".format, na_rep=""
        )
    )
    return figure


# %% [markdown]
# The cell shows one day's return in three pictures and, as a printed table, its parts. By
# default the day is the one with the largest residual return; set `DAY` to another day's
# index in the window. If a loading is negative, its bar points against the factor's own move;
# the printed table shows both. The red mark is the same number in all three pictures, each on
# its own scale: the bar, the distance to the line of panel 5, and the step of the cumulative
# residual return.
#
# [Errors and residuals](https://en.wikipedia.org/wiki/Errors_and_residuals)


# %%
# The day: its index in the window, 0 is the oldest; None: the largest residual return.
DAY: int | None = None
fig_day = show_day(DAY)
fig_day  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# The cell plots, over the whole window, the running sum of each part of the stock's return as
# split above: the constant, the `MARKET` part (the loading times the return of `MARKET`), the
# `SECTOR` part and the residual return. They are not the ETFs' own returns. The parts add up
# to the stock's return on every single day, so their running sums add up too; the red line is
# the cumulative residual return. A small loading keeps its part's line flat; try `SHOWN =
# date(2020, 3, 31)`, a year with large market moves.

# %%
fig_all_days = Figure(figsize=(10, 4), layout="constrained")
ax = fig_all_days.subplots()
ax.plot(window.index, 100 * window[INSTRUMENT].cumsum(), color="tab:blue", label=INSTRUMENT)
part_labels = {
    name: f"{part_names[name]} ({loading:+.2f} \u00d7 {name})"
    for name, loading in zip((MARKET, SECTOR), model.loadings[0], strict=True)
}
for (kind, part), color in zip(parts.items(), colors, strict=True):
    ax.plot(
        part.index,
        100 * part.cumsum(),
        linewidth=0.9,
        color=color,
        label=part_labels.get(str(kind), str(kind)),
        linestyle="--" if kind == "constant" else "-",
    )
ax.set_ylabel("sum of log returns, %")
ax.legend()
fig_all_days  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 5. What does the leftover look like?
#
# The cell plots a histogram of the residual returns with a bell curve (grey) of the same
# spread, and their rolling volatility. It prints the volatility, skewness, excess kurtosis
# and autocorrelations of the fit. Compare the tails of the histogram with the bell curve, and
# look whether the volatility stays level over the year. The table describes this one year;
# chance alone moves an autocorrelation within about the ± shown, and now and then beyond it.
# Whether residual returns can be predicted is not asked here.
#
# [Kurtosis](https://en.wikipedia.org/wiki/Kurtosis) ·
# [autocorrelation](https://en.wikipedia.org/wiki/Autocorrelation)

# %%
fig_leftover = Figure(figsize=(11, 4), layout="constrained")
ax_histogram, ax_volatility = fig_leftover.subplots(1, 2)
ax_histogram.hist(100 * model_residual_returns, bins=40, density=True, alpha=0.7)
low, high = ax_histogram.get_xlim()
grid = np.linspace(low, high, 200)
mean, sd = 100 * float(model_residual_returns.mean()), 100 * float(model_residual_returns.std())
bell = np.exp(-(((grid - mean) / sd) ** 2) / 2) / (sd * np.sqrt(2 * np.pi))
ax_histogram.plot(grid, bell, color="gray")
ax_histogram.set(title="residual returns", xlabel="%", ylabel="share of days per %")
rolling = model_residual_returns.rolling(21).std() * np.sqrt(252)
ax_volatility.plot(rolling.index, 100 * rolling)
ax_volatility.set(title="volatility of the last 21 returns", ylabel="% per year", ylim=(0, None))
ax_volatility.tick_params(axis="x", rotation=30)
noise = 2 / np.sqrt(len(model_residual_returns))
print(
    pd.Series(
        {
            "volatility per year, weighted as in the fit": (
                f"{model.residual_standard_deviation[0] * np.sqrt(252):.1%}"
            ),
            "skewness": f"{model.residual_return_skewness[0]:+.2f}",
            "excess kurtosis (bell curve: 0)": f"{model.residual_return_excess_kurtosis[0]:+.2f}",
            "autocorrelation": f"{model.residual_return_autocorrelation[0]:+.2f}",
            "autocorrelation of the squares": (
                f"{model.squared_residual_return_autocorrelation[0]:+.2f}"
            ),
            "  sampling noise of both": f"±{noise:.2f}",
        }
    ).to_string()
)
fig_leftover  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 6. Does the answer change over time?
#
# The cell draws the five panels of the far-apart refits in one picture, one color per refit,
# and prints the loadings of each fit with their standard errors. Compare the slopes on the
# market (panels 1 and 2) across the years. Compare the differences between the loadings of
# the fits with their standard errors: if they are of the same size, the fits do not show
# whether the loadings moved. Cell 8 looks at all of them.
#
# [Sampling error](https://en.wikipedia.org/wiki/Sampling_error)

# %%
fig_far_apart = Figure(figsize=(12, 7), layout="constrained")
axes_far_apart = panel_axes(fig_far_apart)
for refit, color, marker in zip(
    FAR_APART, ("tab:blue", "tab:orange", "tab:green"), ("o", "^", "s"), strict=True
):
    shown = window_of(refit)
    weights = model_of(shown).weights
    for ax, at, slope in zip(
        axes_far_apart, panel_points(shown, shown), panel_slopes(shown), strict=True
    ):
        draw_points(ax, at, weights, color, marker)
        draw_line(ax, at, weights, slope, color, f"{refit.year}: ")
far_apart_loadings = {}
for refit in FAR_APART:
    refit_model = model_of(window_of(refit))
    far_apart_loadings[refit] = [
        *refit_model.loadings[0],
        *refit_model.loading_standard_errors[0],
    ]
print(
    pd.DataFrame(
        far_apart_loadings,
        index=[
            f"loading on {MARKET}",
            f"loading on {SECTOR}",
            f"standard error of the loading on {MARKET}",
            f"standard error of the loading on {SECTOR}",
        ],
    ).to_string(float_format="{:.3f}".format)
)
fig_far_apart  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 7. What does one refit change?
#
# The cell draws the five panels of two adjacent refits of the calm period: the older fit in
# red, the newer in blue. The oldest days have dropped out (red crosses), new ones have come
# in (blue triangles), and the rest (grey) count less. Compare how much the lines of panels 1
# and 2 tilt with how much the two loadings, the numbers in panels 4 and 5 (drawn for the
# newer fit), change.
#
# [Moving window](https://en.wikipedia.org/wiki/Moving_average)


# %%
def draw_refit(older: date, newer: date, title: str) -> Figure:
    """The five panels of two adjacent refits."""
    before, after = window_of(older), window_of(newer)
    weights_before, weights_after = model_of(before).weights, model_of(after).weights
    dropped = ~before.index.isin(after.index)
    added = ~after.index.isin(before.index)
    figure = Figure(figsize=(12, 7), layout="constrained")
    for ax, at_before, at_after, slope_before, slope_after in zip(
        panel_axes(figure),
        panel_points(before, after),
        panel_points(after, after),
        panel_slopes(before),
        panel_slopes(after),
        strict=True,
    ):
        for (x, y), weights, shown, color, marker in (
            (at_after, weights_after, ~added, "tab:gray", "o"),
            (at_before, weights_before, dropped, "tab:red", "x"),
            (at_after, weights_after, added, "tab:blue", "^"),
        ):
            draw_points(ax, (x[shown], y[shown]), weights[shown], color, marker)
        draw_line(ax, at_before, weights_before, slope_before, "tab:red", f"{older}: ")
        draw_line(ax, at_after, weights_after, slope_after, "tab:blue", f"{newer}: ")
    figure.suptitle(title)
    return figure


fig_calm = draw_refit(*ADJACENT["Calm"], "Calm")
fig_calm  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# The cell draws the same pictures for two adjacent refits around the Covid crash. Look for
# new days (blue triangles) that lie far outside the dots of the old window. Compare how much
# the lines of panels 1 and 2 tilt, and how much the loadings change, with the calm period.
#
# [Influential observation](https://en.wikipedia.org/wiki/Influential_observation)

# %%
fig_covid = draw_refit(*ADJACENT["Covid"], "Covid")
fig_covid  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 8. How do the slopes move?
#
# The cell fits the model at every month-end from the first with enough returns behind it, and
# plots how the slopes, the constant and the R² move over the years. The first picture is the
# easiest to read: the stock's slope on the market alone, and its loading on `SECTOR`, each
# with a band of two standard errors. Look whether the lines leave their bands over the years,
# and whether the constant's band contains zero. A band that contains zero does not tell the
# constant apart from zero.
#
# [Standard error](https://en.wikipedia.org/wiki/Standard_error) ·
# [beta in finance](https://en.wikipedia.org/wiki/Beta_%28finance%29)

# %%
month_ends = sorted(engine.refit_sessions(RefitSchedule.LAST_SESSION_OF_MONTH, SESSIONS))
# From the first month-end with enough returns behind it.
REFITS = [refit for refit in month_ends if SESSIONS.index(refit) >= MIN_OBSERVATIONS]
models = {refit: model_of(window_of(refit)) for refit in REFITS}
market_only = {refit: fit(window_of(refit), INSTRUMENT, (MARKET,)) for refit in REFITS}
history = pd.DataFrame({refit: panel_slopes(window_of(refit)) for refit in REFITS}).T
history.columns = pd.Index(["1", "2", "3", "4", "5"])


def band(ax: Axes, values: Sequence[float], errors: Sequence[float], label: str) -> None:
    center, error = np.array(values), np.array(errors)
    at = pd.DatetimeIndex(REFITS)
    ax.plot(at, center, linewidth=0.9, label=label)
    ax.fill_between(at, center - 2 * error, center + 2 * error, alpha=0.2)


fig_slopes = Figure(figsize=(12, 7), layout="constrained")
(ax_loadings, ax_others), (ax_constant, ax_r2) = fig_slopes.subplots(2, 2, sharex=True)
band(
    ax_loadings,
    [float(m.loadings[0, 0]) for m in market_only.values()],
    [float(m.loading_standard_errors[0, 0]) for m in market_only.values()],
    f"2: {INSTRUMENT} on {MARKET}",
)
band(
    ax_loadings,
    [float(m.loadings[0, 1]) for m in models.values()],
    [float(m.loading_standard_errors[0, 1]) for m in models.values()],
    f"5: {INSTRUMENT} on {SECTOR} | {MARKET}",
)
for panel, label in (
    ("1", f"1: {SECTOR} on {MARKET}"),
    ("3", f"3: {INSTRUMENT} on {SECTOR}"),
    ("4", f"4: {INSTRUMENT} on {MARKET} | {SECTOR}"),
):
    ax_others.plot(REFITS, history[panel], linewidth=0.9, label=label)
band(
    ax_constant,
    [100 * 252 * float(m.constants[0]) for m in models.values()],
    [100 * 252 * float(m.constant_standard_errors[0]) for m in models.values()],
    "constant, % per year",
)
ax_constant.axhline(0, color="black", linewidth=0.6)
ax_r2.plot(REFITS, [float(m.r_squared[0]) for m in models.values()], label="R²")
ax_r2.set_ylim(0, 1)
for ax in (ax_loadings, ax_others, ax_constant, ax_r2):
    ax.legend(loc="best", fontsize="small")
fig_slopes  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 9. Does it work on new days?
#
# The cell explains each month's returns twice and plots the explained return against the
# actual one. Left, each month is explained by the fit at its end, which has seen it; right,
# by the fit before it, which has not. Compare the two R² in the titles: if they are close, a
# fit still holds in the month after it. It explains a return once the returns of `MARKET` and
# `SECTOR` of the same day are known; it does not forecast.
#
# [Out-of-sample](https://en.wikipedia.org/wiki/Cross-validation_%28statistics%29) ·
# [R²](https://en.wikipedia.org/wiki/Coefficient_of_determination)

# %%
explained = []
for before, after in pairwise(REFITS):
    month = returns_between(INSTRUMENT, SESSIONS.index(before), SESSIONS.index(after))
    y, x = month[[INSTRUMENT]].to_numpy(), month[[MARKET, SECTOR]].to_numpy()
    only = market_only[before]
    residuals = {
        refit: residual_returns(y, x, models[refit].constants, models[refit].loadings)[:, 0]
        for refit in (before, after)
    }
    explained.append(
        pd.DataFrame(
            {
                "refit": before,
                "in sample": y[:, 0] - residuals[after],
                "out of sample": y[:, 0] - residuals[before],
                INSTRUMENT: y[:, 0],
                f"{INSTRUMENT} - {MARKET}": y[:, 0] - x[:, 0],
                f"{INSTRUMENT} - {SECTOR}": y[:, 0] - x[:, 1],
                f"regression on {MARKET}": residual_returns(
                    y, x[:, :1], only.constants, only.loadings
                )[:, 0],
                "regression on both": residuals[before],
            },
            index=month.index,
        )
    )
days = pd.concat(explained)

fig_new_days = Figure(figsize=(10, 5), layout="constrained")
for ax, name in zip(
    fig_new_days.subplots(1, 2, sharex=True, sharey=True),
    ("in sample", "out of sample"),
    strict=True,
):
    unexplained = ((days[INSTRUMENT] - days[name]) ** 2).sum()
    total = ((days[INSTRUMENT] - days[INSTRUMENT].mean()) ** 2).sum()
    ax.scatter(100 * days[name], 100 * days[INSTRUMENT], s=6, alpha=0.4)
    ax.axline((0, 0), slope=1, color="black", linewidth=0.8)
    ax.set(
        title=f"{name}: R² {1 - unexplained / total:.2f}",
        xlabel="explained return, %",
        ylabel=f"{INSTRUMENT}, %",
    )
fig_new_days  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 10. Is the regression worth it?
#
# The cell compares the volatility of the stock's own returns with four ways of taking the
# market and sector out of them, in the month after each fit, and prints the median month of
# each. Each box shows the volatility over all months; the few most extreme months lie outside
# the picture. Compare the medians printed in the cell's output: how much does subtracting the
# return of `SECTOR` remove, and how much more does the regression on both remove?
#
# [Volatility](https://en.wikipedia.org/wiki/Volatility_%28finance%29) ·
# [box plot](https://en.wikipedia.org/wiki/Box_plot)

# %%
METHODS = [
    INSTRUMENT,
    f"{INSTRUMENT} - {MARKET}",
    f"{INSTRUMENT} - {SECTOR}",
    f"regression on {MARKET}",
    "regression on both",
]
monthly = 100 * np.sqrt(252) * days.groupby("refit")[METHODS].std()
fig_worth_it = Figure(figsize=(10, 4), layout="constrained")
ax = fig_worth_it.subplots()
ax.boxplot([monthly[m] for m in METHODS], tick_labels=METHODS, showfliers=False)
ax.set(ylabel="% per year", ylim=(0, None))
print(monthly.median().to_string(float_format="{:.1f} % (median month)".format))
fig_worth_it  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 11. Do the loadings last?
#
# The cell takes each bank's slope on `MARKET` alone and its loading on `SECTOR` at each
# year's last session, and plots each year's value against the next. Each dot is one bank in
# one year; on the dashed line nothing would change. If the fitted line (solid) is flatter
# than the dashed one, a high value tends to be lower a year later, and a low one higher. Part
# of that is estimation error, since the highest estimates are partly high by chance.
#
# [Regression toward the mean](https://en.wikipedia.org/wiki/Regression_toward_the_mean)

# %%
years = sorted({s.year for s in SESSIONS})
ends = [max(s for s in SESSIONS if s.year == year) for year in years]
ends = [end for end in ends if SESSIONS.index(end) >= MIN_OBSERVATIONS]
# Per bank (column) and year (row) the slope of panel 2 and that of panel 5.
slopes_of = {bank: [panel_slopes(window_of(end, bank)) for end in ends] for bank in BANKS}
yearly = {
    f"simple regression slope on {MARKET}": pd.DataFrame(
        {bank: [s[1] for s in slopes_of[bank]] for bank in BANKS}
    ),
    f"loading on {SECTOR}": pd.DataFrame({bank: [s[4] for s in slopes_of[bank]] for bank in BANKS}),
}
fig_last = Figure(figsize=(11, 5), layout="constrained")
for ax, (title, table) in zip(fig_last.subplots(1, 2), yearly.items(), strict=True):
    for bank in BANKS:
        ax.plot(table[bank].iloc[:-1], table[bank].iloc[1:], "o", markersize=4, label=bank)
    this_year = table.iloc[:-1].to_numpy().ravel()
    next_year = table.iloc[1:].to_numpy().ravel()
    slope, intercept = np.polyfit(this_year, next_year, 1)
    ax.axline((0, intercept), slope=slope, color="black", linewidth=1)
    ax.axline((1, 1), slope=1, color="gray", linewidth=0.8, linestyle="--")
    correlation = np.corrcoef(this_year, next_year)[0, 1]
    ax.set(
        title=f"{title}\nfitted line: slope {slope:.2f}, correlation {correlation:.2f}",
        xlabel="one year",
        ylabel="the next",
    )
    ax.set(xlim=(min(this_year) - 0.1, max(this_year) + 0.1))
    ax.set(ylim=(min(next_year) - 0.1, max(next_year) + 0.1))
ax.legend(loc="lower right", fontsize="small")  # the right one has room for it
fig_last  # noqa: B018  # the cell's output in Jupyter

# %% [markdown]
# ## 12. Try it yourself
#
# Change cell 0 and run everything again.
#
# - `INSTRUMENT = "JPM"`: one of the largest holdings of `SECTOR`, so `SECTOR` partly is
#   JPM and the loading on it is inflated.
# - `HALF_LIFE = 21`: only recent days count; n_eff shrinks and the slopes jump around.
# - `HALF_LIFE = None`: every day counts the same, also in the fits of the other cells.
# - `SHOWN = date(2020, 3, 31)`: the year that ends in the Covid crash.

# %% [markdown]
# ## 13. Caveats
#
# The cells explain how a fit works; they are not evidence that a factor model predicts
# returns.
#
# - **Survivorship bias**: the banks were chosen with today's knowledge, from companies still
#   listed.
# - **XLF overlaps the banks**: several of them are among its largest holdings, so their XLF
#   loadings are inflated (see `INSTRUMENT = "JPM"` above).
# - **One stock**: cells 1 to 10 show one stock, `INSTRUMENT`; only cell 11 uses all `BANKS`.
