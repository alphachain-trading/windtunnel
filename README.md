# windtunnel

windtunnel is a Python framework for reproducible backtests of trading strategies. Every run uses frozen market data and is stored with its full configuration, so any result can be rerun exactly and compared with other runs.

## Why

- **Repeatable.** Every run reads one snapshot: a frozen market-data set that is never
  modified. A run config names the snapshot, the period, the strategy and every component
  with all its parameters.
- **Checked.** A run is identified by its run config, the code and the environment.
  Running it again with all three unchanged is a repeat run: by default, windtunnel runs
  it in full and compares its fingerprint with the stored run result.
- **Causal.** A strategy sees only data available at its decision time
  ([ADR 0001](/docs/adr/0001-causality-contract.md)).
- **Traceable.** Each run result stores the result tables (ledger, cost lines, dividend
  lines, orders, fills, audit trail) and the provenance: the code and environment that
  produced it.
- **Inspectable.** Trace records hold a component's values at each decision, for example a
  pair strategy's z-score and the fit behind its hedge ratio. They are stored next to the
  run result and never affect it.

A run is a backtest; windtunnel says run. Parameter sweeps and optimisation over many runs,
and a tool to analyse run results and traces, are planned, not built yet.

## Status

- A personal research framework by one developer.
- The API is unstable and changes without notice.
- Issues and pull requests may go unanswered.
- The tutorials use Yahoo Finance data through yfinance. They pick companies still
  listed at the period end, so their run results carry survivorship bias. Yahoo data is
  for personal use only.
- Nothing here is investment advice.

## Setup

You need [uv](https://docs.astral.sh/uv/) and git. uv installs Python 3.14 if needed
(windtunnel needs 3.13 or later).

```
git clone https://github.com/alphachain-trading/windtunnel.git
cd windtunnel
uv sync --python 3.14
```

## First run

```
uv run python demos/first_run.py
```

`uv run` uses the project's environment; after `source .venv/bin/activate` (Linux, macOS)
`python demos/first_run.py` does the same.

The demo builds a small synthetic snapshot with invented tickers, so it needs no network.
It runs a strategy that opens one long and one short position on the native backend and
prints the main result tables, the total net PnL, the run outcome and where the run result
and the run log are stored. Run it a second time: the run outcome changes from `new` to
`reproduced`.

Runs and snapshots are stored in the data root: an existing directory named in
`WINDTUNNEL_DATA` if set, otherwise the platform's user data directory (on Linux
`$XDG_DATA_HOME/windtunnel`, usually `~/.local/share/windtunnel`), created on first use
([ADR 0002](/docs/adr/0002-snapshot.md)).

Next, [residual pairs trading on one sector](/demos/residual_pairs_trading_sector_tutorial.py)
walks through a full strategy on real data, step by step. It downloads from Yahoo Finance on
its first start. After it,
[the trades of the multi-sector run](/demos/residual_pairs_trading_multi_sector_tutorial.py)
shows where the trade PnL of all 11 sectors came from, per sector, year and pair; it needs
the snapshot of [`demos/sectors_snapshot.py`](/demos/sectors_snapshot.py) first. Each tutorial
(`demos/*_tutorial.py`, a notebook through jupytext) explains one part of windtunnel step by
step, from the factor model to a full strategy; the other scripts in [`demos/`](/demos/) are
short runnable examples.

To open a tutorial as a notebook, start JupyterLab with jupytext and use "Open With →
Jupytext Notebook" on the file:

```
uv run --with jupyterlab --with jupytext jupyter lab
```

## Documentation

- [Glossary](/GLOSSARY.md): the terms windtunnel uses, and the ones it avoids.
- [Architecture decision records](/docs/adr/): why the code is the way it is.

## Licence

MIT; see [LICENSE](/LICENSE).
