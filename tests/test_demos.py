"""Smoke test of the demos (#84): every script in `demos/` runs, twice in a row.

Each demo without an in-process test of its own (below) runs as a script in its own
process, as from the command line, with a temporary data root through `WINDTUNNEL_DATA`
and a working directory outside the repo. Running it as a script puts its directory on
`sys.path`, which makes the demo's own module importable for Run. A new demo is covered
without test changes, unless it needs network data or writes a report.

Demos use the normal data root (ADR 0002, Data root; #64). Its snapshot store must be
the same after both runs: a demo reuses its snapshot instead of building a new one on
every run. A demo that executes a run prints its run outcome: `new` on the first start
and `reproduced` on the second, a repeat run (ADR 0006, Repeat runs), with no second run
directory and no mismatch. A demo that only builds a snapshot is listed in
`SNAPSHOT_ONLY` and must not create a run result; every other demo must report both run
outcomes, so a new demo cannot pass without running.

A demo that needs data from the network has a preparation step (`PREPARATIONS`, by demo
name), run before its two runs. It builds the demo's own request in-process into a
scratch snapshot store, with `yfinance.Ticker` replaced by responses from
`tests/yfinance_responses.py`, which fills the demo's download cache in the test's
temporary data root. The demo runs then read only that cache. Demos without a
preparation step stay covered without test changes.

The preparation step returns the `instruments` table (with `fetched_at`) of its scratch
snapshot. After both runs the demo's snapshot must have an equal table: the demo read
the prepared cache entries instead of downloading, which would give new fetch times.

The demos in `REPORT_DEMOS` write a report and have their own test, parametrized over
them, which runs each as `__main__` in this process (`runpy`), twice: neither the filters
for the report libraries' warnings nor the network guard reaches a subprocess, and a
refresh there would download from Yahoo (D2 on #167). They have no entry in
`PREPARATIONS`; `REPORT_DEMOS` names each one's preparation step, which the test calls
itself, and `yfinance.Ticker` stays replaced during both runs. The caller's matplotlib
backend is `pdf` and must be unchanged after each run (#186), and every
`matplotlib.figure.Figure` the demo leaves in its namespace must draw to PNG.

An entry of `REPORT_DEMOS` also names the demo's trace selection (D24 on #220). For a demo
with one, each selected kind is written on the first run and reused, equal, on the second,
as its run log states; the demo plots at least one figure; and the run shows what the
demo's cells need, which each entry's cell check states. The M2 explained demos need an
`open`, a signal blocked by the cooldown, an invalid fit, a `z_score_exit` and a `time_stop`,
and a level that equals the log close before the first dividend and differs from it after.
The sector notebook (#321) has its own check and needs:

- several pairs selected at a refit;
- two intents active at once;
- a gross-cap veto behind an earlier candidate pair's passed `open`;
- both exit reasons;
- a `z_reversal` failure at a `z_threshold` pass, and a `cost_filter` failure at an unsizable
  estimate.

An entry may also name the demo whose run it explains, and its run then has that demo's run
config ID (D4 on #236).

`factor_model_explained` neither runs nor reports. Its own in-process test, offline for the
same reason, compares the figures and tables of the notebook with its model (#281).
"""

from __future__ import annotations

import importlib.util
import io
import logging
import math
import os
import runpy
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date
from itertools import combinations, pairwise
from pathlib import Path
from types import ModuleType
from typing import Any, Final

import matplotlib
import numpy as np
import pandas as pd
import pyarrow as pa
import pytest
import yfinance  # type: ignore[import-untyped]  # no stubs or py.typed
from matplotlib.artist import Artist
from matplotlib.collections import PathCollection
from matplotlib.figure import Figure
from matplotlib.lines import AxLine, Line2D
from numpy.typing import NDArray

from tests import yfinance_responses as yr
from tests.report_guards import (
    REPORT_WARNING_FILTERS,
    pdf_backend,  # noqa: F401  # a fixture, requested by name
    refuse_network,
)
from tests.synthetic_factor_pair import LOADINGS, synthetic_factor_pair_bars
from windtunnel.importers import build_yfinance_snapshot
from windtunnel.kernel import Instrument, Session
from windtunnel.persistence import read_run_result, read_trace, trace_kind_dir
from windtunnel.run import resolve_data_root, run_config_id
from windtunnel.snapshot import SnapshotRequest, YfinanceParameters, read_snapshot
from windtunnel.strategy_interface import BarField

REPO_ROOT = Path(__file__).resolve().parents[1]
DEMOS = sorted(p for p in (REPO_ROOT / "demos").glob("*.py") if p.name != "__init__.py")


def _load(demo: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"_demo_{demo.stem}", demo)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _prepare_yfinance_snapshot(
    demo: Path, data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> pa.Table:
    """Fill the demo's download cache from fixture responses, one price level per ticker."""
    request = _load(demo).snapshot_request()
    # One price level per ticker, so the responses differ.
    bases = {ticker: 25.0 + 10.0 * n for n, ticker in enumerate(request.instruments)}
    return _build_from_responses(
        request, data_root, monkeypatch, lambda ticker, dates: yr.response(bases[ticker], dates)
    )


def _factor_pair_responder(
    first: Instrument,
    second: Instrument,
    market: Instrument,
    sector: Instrument,
    gap: tuple[date, date] | None,
) -> Callable[[str, list[date]], pd.DataFrame]:
    """The fixture responses with the closes of `synthetic_factor_pair_bars` for the given
    roles, so each ticker has its own return path and the factor model's fit is valid (D4 on
    #198). With `gap`, the second leg has no bars in that range of dates."""

    def respond(ticker: str, dates: list[date]) -> pd.DataFrame:
        bars = synthetic_factor_pair_bars(
            tuple(Session(d) for d in dates), first, second, market, sector, seed=0
        )
        closes = np.array([bar.close for bar in bars if bar.instrument == ticker], dtype=np.float64)
        if ticker != second or gap is None:
            return yr.response_from_closes(closes, dates)
        kept = [i for i, d in enumerate(dates) if not gap[0] <= d <= gap[1]]
        return yr.response_from_closes(closes[kept], [dates[i] for i in kept])

    return respond


def _factor_pair_roles(demo: Path) -> tuple[Instrument, Instrument, Instrument, Instrument]:
    """The roles of `_factor_pair_responder` for a factor-pair demo, from its run config: the
    strategy's fixed pair, first leg first, then its factors, market first. Not the snapshot
    request's instruments, which `SnapshotRequest` sorts (#276)."""
    (entry,) = _load(demo).run_config("0" * 64).strategies
    first, second = entry.params["pair_selection"]["pair"]
    market, sector = entry.params["factor_model"]["factors"]
    return Instrument(first), Instrument(second), Instrument(market), Instrument(sector)


def _prepare_factor_pair_snapshot(
    demo: Path, data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> pa.Table:
    """Fill the demo's download cache from the responses of `_factor_pair_responder`, for the
    roles of its run config, without a gap."""
    return _build_from_responses(
        _load(demo).snapshot_request(),
        data_root,
        monkeypatch,
        _factor_pair_responder(*_factor_pair_roles(demo), None),
    )


# The second leg (MA for the factor pair) has no bars in this range, so the refits whose
# hedge window holds fewer than `hedge.min_observations` valid sessions are invalid (D20 on
# #220; the same gap for the residual pair's explained demo, #273).
_PAIR_GAP: Final = (date(2019, 3, 1), date(2019, 4, 15))


def _ou_pair_closes(count: int) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """The closes of both legs over `count` sessions (D20 on #220): the second leg's log
    close a driftless random walk from log 60, the spread an Ornstein-Uhlenbeck process with
    a half-life of 10 sessions and a stationary standard deviation of 0.02, sampled as an
    AR(1), and the first leg's log close 0.1 + 0.8 · the second's + the spread. Seed 0."""
    rng = np.random.default_rng(0)
    log_second = np.log(60.0) + np.cumsum(np.r_[0, 0.01 * rng.standard_normal(count - 1)])
    phi = 0.5 ** (1 / 10)
    innovation_sd = 0.02 * np.sqrt(1 - phi**2)
    spread = np.empty(count)
    spread[0] = 0.02 * rng.standard_normal()
    for t in range(1, count):
        spread[t] = phi * spread[t - 1] + innovation_sd * rng.standard_normal()
    log_first = 0.1 + 0.8 * log_second + spread
    return np.round(np.exp(log_first), 6), np.round(np.exp(log_second), 6)


def _prepare_ou_pair_snapshot(
    _demo: Path, data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> pa.Table:
    """Fill the download cache of `demos/pairs_trading_explained.py` from fixture responses
    with the closes of `_ou_pair_closes`, the second leg without bars in `_PAIR_GAP`.
    Each leg also has the dividend and the split of `tests/yfinance_responses.py` (D20 on
    #220).

    The notebook's request is top-level code that runs the whole demo when loaded, so the
    request of its default pair is stated here. If the two differ, the demo misses the
    prepared cache and its download fails on the refused network."""
    first, second = Instrument("KO"), Instrument("PEP")
    request = SnapshotRequest(
        instruments=(first, second),
        period_start=Session(date(2014, 10, 1)),
        period_end=Session(date(2025, 12, 31)),
        exchange="XNYS",
        source_parameters=YfinanceParameters(),
    )

    def respond(ticker: str, dates: list[date]) -> pd.DataFrame:
        first_closes, second_closes = _ou_pair_closes(len(dates))
        if ticker == first:
            return yr.response_from_closes(first_closes, dates)
        kept = [i for i, d in enumerate(dates) if not _PAIR_GAP[0] <= d <= _PAIR_GAP[1]]
        return yr.response_from_closes(second_closes[kept], [dates[i] for i in kept])

    return _build_from_responses(request, data_root, monkeypatch, respond)


def _prepare_explained_factor_pair_snapshot(
    _demo: Path, data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> pa.Table:
    """Fill the download cache of `demos/residual_pairs_trading_explained.py` from the
    responses of `_factor_pair_responder`, the second leg without bars in `_PAIR_GAP` so that
    refits become invalid. Each ticker also has the dividend and the split of
    `tests/yfinance_responses.py`.

    The request is that of `demos/residual_pairs_trading_report.py`, the notebook's run being
    the report demo's. The notebook's own request is top-level code and is not compared with
    this one here; a drift makes the notebook build another snapshot, which the instruments
    check of the test catches. The roles are those of the report demo's run config."""
    report_demo = REPO_ROOT / "demos" / "residual_pairs_trading_report.py"
    return _build_from_responses(
        _load(report_demo).snapshot_request(),
        data_root,
        monkeypatch,
        _factor_pair_responder(*_factor_pair_roles(report_demo), _PAIR_GAP),
    )


def _build_from_responses(
    request: SnapshotRequest,
    data_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    respond: Callable[[str, list[date]], pd.DataFrame],
) -> pa.Table:
    """Fill the download cache of `data_root` with `respond(ticker, dates)` for every
    ticker of `request`, through the real importer, and return the `instruments` table of
    the scratch snapshot it builds."""

    class FixtureTicker:
        def __init__(self, ticker: str) -> None:
            self._ticker = ticker

        def history(self, *, start: str, end: str, **_: object) -> object:
            last = date.fromisoformat(end).toordinal() - 1
            dates = yr.sessions(date.fromisoformat(start), date.fromordinal(last))
            return respond(self._ticker, dates)

    monkeypatch.setattr(yfinance, "Ticker", FixtureTicker)
    demo_root = resolve_data_root(data_root)
    scratch_store = data_root / "scratch-snapshots"
    scratch_store.mkdir()
    snapshot_id = build_yfinance_snapshot(scratch_store, demo_root.download_cache, request)
    return read_snapshot(scratch_store, snapshot_id).instruments


# The sector notebook's fixture (#321): ten financial tickers and two factors. Five planted
# pairs (`_SECTOR_PAIRS`) have a stationary spread (AR(1), half-life 2 sessions); the other
# pairs share only the factors. Until session `_SECTOR_RW_END` the planted spreads are random
# walks, so that some early refits select no pair (the notebook's per-refit tables must cope
# with them). Every planted spread gets a scheduled common jump, at session
# 620 and every 63 sessions after it, alternating in sign and growing along the pairs, so
# that several planted pairs pass the entry conditions together and the gross cap binds on
# every seed checked (0 to 9). BRK-B starts at 20000, so a leg of it rounds to zero shares
# and the cost filter's unsizable failure occurs by construction.
_SECTOR_PAIRS: Final = (("BRK-B", "JPM"), ("V", "MA"), ("BAC", "WFC"), ("GS", "MS"), ("C", "AXP"))
_SECTOR_BETA: Final = 1.5
_SECTOR_PHI: Final = 0.5 ** (1 / 2)
_SECTOR_INNOVATION_SD: Final = 0.003
_SECTOR_STEP_SD: Final = 0.02
_SECTOR_RW_END: Final = 600  # before it the planted spreads are random walks, not stationary
_SECTOR_JUMP_START: Final = 620
_SECTOR_JUMP_EVERY: Final = 63
_SECTOR_JUMPS: Final = (4.0, 4.5, 5.0, 5.5, 6.0)  # in stationary standard deviations, per pair
_SECTOR_BASE: Final = {"BRK-B": 20000.0}  # every other ticker starts at 100


def _sector_closes(count: int, seed: int = 0) -> dict[str, NDArray[np.float64]]:
    """The closes of the twelve tickers of `demos/financials_snapshot.py` over `count`
    sessions. The draw order is fixed (the market, the sector, one unused innovation, then per
    planted pair its level steps and its innovations): the thresholds of
    `_assert_the_sector_run_shows_the_cells` were checked for seeds 0 to 9 with it."""
    rng = np.random.default_rng(seed)
    market = 0.0004 + 0.010 * rng.standard_normal(count - 1)
    sector = 0.8 * market + 0.0002 + 0.006 * rng.standard_normal(count - 1)
    rng.standard_normal(count)  # unused, kept for the draw order
    returns = {"SPY": market, "XLF": sector}
    stationary_sd = _SECTOR_INNOVATION_SD / np.sqrt(1 - _SECTOR_PHI**2)
    for k, (first, second) in enumerate(_SECTOR_PAIRS):
        level = np.r_[0, np.cumsum(_SECTOR_STEP_SD * rng.standard_normal(count - 1))]
        innovations = _SECTOR_INNOVATION_SD * rng.standard_normal(count)
        spread = np.empty(count)
        spread[0] = innovations[0] / np.sqrt(1 - _SECTOR_PHI**2)
        for t in range(1, count):
            persistence = _SECTOR_PHI if t >= _SECTOR_RW_END else 1.0  # 1.0: a random walk
            spread[t] = persistence * spread[t - 1] + innovations[t]
            if t >= _SECTOR_JUMP_START and (t - _SECTOR_JUMP_START) % _SECTOR_JUMP_EVERY == 0:
                sign = 1 if ((t - _SECTOR_JUMP_START) // _SECTOR_JUMP_EVERY) % 2 == 0 else -1
                spread[t] += sign * _SECTOR_JUMPS[k] * stationary_sd
        second_level = (level - spread) / _SECTOR_BETA
        for j, (name, lv) in enumerate(((first, level), (second, second_level))):
            on_market, on_sector = 0.6 + 0.1 * k, 0.8 - 0.1 * j
            returns[name] = on_market * market + on_sector * sector + np.diff(lv)
    return {
        name: np.round(_SECTOR_BASE.get(name, 100.0) * np.exp(np.r_[0, np.cumsum(r)]), 6)
        for name, r in returns.items()
    }


def _prepare_sector_snapshot(
    _demo: Path, data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> pa.Table:
    """Fill the download cache of `demos/residual_pairs_trading_sector_explained.py` with the
    closes of `_sector_closes`, for the request of `demos/financials_snapshot.py`, the M5
    snapshot, which the notebook restates. A drift makes the notebook build another snapshot,
    which the refused network and the instruments check of the test catch."""
    request = _load(REPO_ROOT / "demos" / "financials_snapshot.py").snapshot_request()
    return _build_from_responses(
        request,
        data_root,
        monkeypatch,
        lambda ticker, dates: yr.response_from_closes(_sector_closes(len(dates))[ticker], dates),
    )


# At least this many sessions with a passed and a vetoed `open` whose lowest candidate index
# is the passed one: a fixture known answer (12 on seed 0, at least 3 on seeds 0 to 9), not a
# rule of the code. The probes that remove the veto or reverse the order give 0.
_MIN_ORDER_SESSIONS: Final = 2


def _assert_the_sector_run_shows_the_cells(run_dir: Path, namespace: dict[str, Any]) -> None:
    """What the sector notebook's cells need (#321), recomputed from the stored run: the
    candidate index from the stored run config's `eligible`, the pair of an `open` from its
    audit legs, the entry-condition records joined on (session, first leg, second leg)."""
    strategy_id = _strategy_id(run_dir)
    result = read_run_result(run_dir)
    config: Any = result.run_config
    eligible: tuple[str, ...] = tuple(
        config["strategies"][0]["strategy"]["params"]["pair_selection"]["eligible"]
    )
    index = {pair: k for k, pair in enumerate(combinations(eligible, 2))}

    # a: several pairs selected at one refit.
    cointegration = read_trace(run_dir, strategy_id, "cointegration").rows
    selected = Counter(r["fit_id"] for r in cointegration if r["selected"])
    assert max(selected.values()) >= 2
    # a2: some refit selects no pair, which the notebook's per-refit tables must cope with.
    selecting_refits = {r["session"] for r in cointegration if r["selected"]}
    assert {r["session"] for r in cointegration} - selecting_refits

    tables = result.tables
    records = [r for r in tables.audit_records if r.strategy_id == strategy_id]
    legs: dict[tuple[str, Session], list[str]] = defaultdict(list)
    for leg in tables.audit_legs:
        if leg.strategy_id == strategy_id and leg.weight is not None:
            legs[(leg.intent_id, leg.session)].append(leg.instrument)
    opens = [r for r in records if r.lifecycle.value == "open"]
    pair_of: dict[tuple[str, Session], tuple[str, str]] = {}
    for r in opens:
        first, second = sorted(legs[(r.intent_id, r.session)], key=eligible.index)
        pair_of[(r.intent_id, r.session)] = (first, second)
    candidate = {key: index[pair] for key, pair in pair_of.items()}
    first_close: dict[str, Session] = {}
    for r in records:
        if r.lifecycle.value == "close":
            first_close[r.intent_id] = min(r.session, first_close.get(r.intent_id, r.session))

    # b: two intents active at once, from a passed `open` up to its first `close`.
    signal_rows: Any = read_trace(run_dir, strategy_id, "signal").rows
    sessions = sorted({r["session"] for r in signal_rows})
    passed = [r for r in opens if r.fate.value == "passed"]
    most_active = max(
        sum(1 for r in passed if r.session <= s < first_close.get(r.intent_id, date.max))
        for s in sessions
    )
    assert most_active >= 2

    # c: the veto order holds at enough mixed sessions (a fixture known answer).
    by_session: dict[Session, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    for r in opens:
        gross_veto = (
            r.fate.value == "vetoed"
            and r.reason is not None
            and r.reason.startswith("gross exposure")
            and "max_gross_exposure" in r.reason
        )
        if r.fate.value == "passed" or gross_veto:
            by_session[r.session][r.fate.value].append(candidate[(r.intent_id, r.session)])
    ordered = [
        s
        for s, fates in by_session.items()
        if fates["passed"] and fates["vetoed"] and min(fates["passed"]) < min(fates["vetoed"])
    ]
    assert len(ordered) >= _MIN_ORDER_SESSIONS

    # d: the notebook's veto table is the audit trail's vetoed `open`s, legs in `eligible` order.
    vetoed = sorted(
        (r.session, *pair_of[(r.intent_id, r.session)], candidate[(r.intent_id, r.session)])
        for r in opens
        if r.fate.value == "vetoed"
    )
    assert vetoed
    table = namespace["vetoes"]
    shown = sorted(
        zip(
            table["session"],
            table["first_leg"],
            table["second_leg"],
            table["candidate"],
            strict=True,
        )
    )
    assert shown == vetoed

    # e: both exit reasons occur.
    assert {"z_score_exit", "time_stop"} <= {r.exit_reason for r in records}

    # f-i: the entry conditions, joined on the decision, not on row position.
    by_kind: dict[str, dict[tuple[Any, Any, Any], Any]] = {}
    for kind in ("z_threshold", "z_reversal", "cost_filter"):
        rows = read_trace(run_dir, strategy_id, kind).rows
        by_kind[kind] = {(r["session"], r["first_leg"], r["second_leg"]): r for r in rows}
        assert len(by_kind[kind]) == len(rows), kind
    keys = by_kind["z_threshold"].keys()
    assert all(by_kind[kind].keys() == keys for kind in by_kind)  # g: the same decisions
    gated = [k for k in keys if by_kind["z_threshold"][k]["passed"]]
    reversal_failed = sum(1 for k in gated if not by_kind["z_reversal"][k]["passed"])
    cost_failed = sum(1 for k in gated if not by_kind["cost_filter"][k]["passed"])
    assert reversal_failed > 0  # f
    assert any(  # h
        by_kind["z_reversal"][k]["passed"]
        and not by_kind["cost_filter"][k]["passed"]
        and by_kind["cost_filter"][k]["unsizable_reason"] is not None
        for k in gated
    )
    assert cost_failed > 0
    assert namespace["summary"][("z_threshold_passes", "fails")].to_dict() == {  # i
        "z_threshold": 0,
        "z_reversal": reversal_failed,
        "cost_filter": cost_failed,
    }


PREPARATIONS: dict[str, Callable[[Path, Path, pytest.MonkeyPatch], pa.Table]] = {
    "yfinance_snapshot": _prepare_yfinance_snapshot,
    "financials_snapshot": _prepare_yfinance_snapshot,
}

# Demos that build a snapshot and execute no run.
SNAPSHOT_ONLY = frozenset({"yfinance_snapshot", "financials_snapshot"})


@dataclass(frozen=True, slots=True)
class ReportDemo:
    """A demo with its own in-process test: its preparation step and its trace selection,
    empty for a demo that traces nothing (D24 on #220)."""

    prepare: Callable[[Path, Path, pytest.MonkeyPatch], pa.Table]
    trace: frozenset[str]
    # The field of the `levels` records that holds the log total-return index.
    level_field: str = "level"
    # The demo whose run config this demo's run has (D4 on #236): the same run config ID.
    same_run_as: str | None = None
    # The cell check of the demo's run, called with the run directory and the demo's namespace;
    # `None` for the M2 check, `_assert_the_trace_shows_the_cells` (#321).
    cells_check: Callable[[Path, dict[str, Any]], None] | None = None


# The demos with their own in-process test below.
REPORT_DEMOS: dict[str, ReportDemo] = {
    "pairs_trading_explained": ReportDemo(
        _prepare_ou_pair_snapshot, frozenset({"fit", "levels", "signal"})
    ),
    "pairs_trading_report": ReportDemo(_prepare_yfinance_snapshot, frozenset()),
    "residual_pairs_trading_explained": ReportDemo(
        _prepare_explained_factor_pair_snapshot,
        frozenset({"factor_fit", "fit", "levels", "signal"}),
        level_field="log_total_return_index",
        same_run_as="residual_pairs_trading_report",
    ),
    "residual_pairs_trading_report": ReportDemo(_prepare_factor_pair_snapshot, frozenset()),
    "residual_pairs_trading_sector_explained": ReportDemo(
        _prepare_sector_snapshot,
        frozenset(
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
        ),
        level_field="log_total_return_index",
        cells_check=_assert_the_sector_run_shows_the_cells,
    ),
}


# The notebook with its own in-process test: no run and no report, but figures.
FACTOR_MODEL_DEMO: Final = "factor_model_explained"
_BANKS: Final = ("JPM", "BAC", "WFC", "C", "GS", "MS", "USB", "PNC")
# Per bank the loadings on (SPY, XLF) of the fixture, all different.
_BANK_LOADINGS: Final = {bank: (0.2 + 0.15 * k, 1.5 - 0.1 * k) for k, bank in enumerate(_BANKS)}


def _prepare_bank_snapshot(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> pa.Table:
    """Fill the download cache of the factor-model notebook: the log returns of each bank are
    its `_BANK_LOADINGS` times those of SPY and XLF plus noise. The notebook's request is
    top-level code, so it is stated here; a drift makes the notebook fetch again, which the
    instruments check of the test catches."""
    request = SnapshotRequest(
        instruments=tuple(Instrument(i) for i in (*_BANKS, "SPY", "XLF")),
        period_start=Session(date(2014, 10, 1)),
        period_end=Session(date(2025, 12, 31)),
        exchange="XNYS",
        source_parameters=YfinanceParameters(),
    )

    def respond(ticker: str, dates: list[date]) -> pd.DataFrame:
        rng = np.random.default_rng(0)
        market = 0.01 * rng.standard_normal(len(dates))
        sector = market + 0.006 * rng.standard_normal(len(dates))
        if ticker in _BANKS:
            on_market, on_sector = _BANK_LOADINGS[ticker]
            own = np.random.default_rng(1 + _BANKS.index(ticker))
            noise = 0.002 * own.standard_normal(len(dates))
            returns = on_market * market + on_sector * sector + noise
        else:
            returns = market if ticker == "SPY" else sector
        return yr.response_from_closes(np.round(100 * np.exp(np.cumsum(returns)), 6), dates)

    return _build_from_responses(request, data_root, monkeypatch, respond)


def test_demos_are_found() -> None:
    assert DEMOS


@pytest.mark.parametrize(
    "demo",
    [d for d in DEMOS if d.stem not in REPORT_DEMOS and d.stem != FACTOR_MODEL_DEMO],
    ids=lambda path: path.stem,
)
def test_a_demo_runs_twice_in_a_row(
    demo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_root = tmp_path / "data"
    data_root.mkdir()
    prepared = (
        PREPARATIONS[demo.stem](demo, data_root, monkeypatch) if demo.stem in PREPARATIONS else None
    )
    env = {**os.environ, "WINDTUNNEL_DATA": str(data_root)}
    snapshot_store = data_root / "snapshots"
    listings: list[list[str]] = []
    outputs: list[str] = []
    for attempt in (1, 2):
        result = subprocess.run(
            [sys.executable, str(demo)],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        assert result.returncode == 0, f"attempt {attempt}:\n{result.stdout}{result.stderr}"
        listings.append(sorted(p.name for p in snapshot_store.iterdir()))
        outputs.append(result.stdout)

    first, second = listings
    assert first, f"no snapshot in {snapshot_store}"
    assert second == first
    runs = data_root / "runs"
    if demo.stem in SNAPSHOT_ONLY:
        assert not runs.exists()
        assert all("run outcome:" not in output for output in outputs)
    else:
        assert "run outcome: new" in outputs[0].splitlines()
        assert "run outcome: reproduced" in outputs[1].splitlines()
        assert len([p for p in runs.iterdir() if not p.name.startswith(".")]) == 1
        assert not (runs / ".mismatch").exists()
    if prepared is not None:
        (snapshot_id,) = second
        assert read_snapshot(snapshot_store, snapshot_id).instruments == prepared


@pytest.fixture
def restore_windtunnel_logger() -> Iterator[None]:
    """A demo run in this process installs a console handler on the captured stderr and
    sets the logger's level; both are undone."""
    logger = logging.getLogger("windtunnel")
    handlers, level = list(logger.handlers), logger.level
    yield
    logger.handlers[:] = handlers
    logger.setLevel(level)


def _printed(output: str, label: str) -> str:
    """The value of the demo's one output line `<label>: <value>`."""
    (value,) = [
        line.removeprefix(f"{label}: ")
        for line in output.splitlines()
        if line.startswith(f"{label}: ")
    ]
    return value


def _with_report_filters[F: Callable[..., None]](test: F) -> F:
    for mark in REPORT_WARNING_FILTERS:
        test = mark(test)
    return test


def _strategy_id(run_dir: Path) -> str:
    """The ID of the one strategy of the stored run config."""
    strategies = read_run_result(run_dir).run_config["strategies"]
    assert isinstance(strategies, list)
    (strategy,) = strategies
    assert isinstance(strategy, dict)
    strategy_id = strategy["id"]
    assert isinstance(strategy_id, str)
    return strategy_id


def _assert_trace_logged(data_root: Path, run_dir: Path, kinds: frozenset[str], how: str) -> None:
    """The newest run log has, for each kind, the line Run logs after storing it: `written`
    or `reused, equal`."""
    log = sorted((data_root / "logs").iterdir())[-1]
    lines = log.read_text(encoding="utf-8").splitlines()
    strategy_id = _strategy_id(run_dir)
    for kind in sorted(kinds):
        path = trace_kind_dir(run_dir, strategy_id, kind)
        expected = f"trace kind {kind} of strategy {strategy_id} {how}: {path}"
        assert [line for line in lines if line.endswith(expected)], (log, expected)


def _assert_the_trace_shows_the_cells(
    snapshot_store: Path, snapshot_id: str, run_dir: Path, level_field: str
) -> None:
    """What the explained demo's cells need (D24 on #220): an `open`, a signal blocked by
    the cooldown, an invalid fit, the exit reasons `z_score_exit` and `time_stop`, and per
    leg a level that equals the log close before the first dividend and differs from it after,
    which the total-return index credits."""
    strategy_id = _strategy_id(run_dir)
    signal = read_trace(run_dir, strategy_id, "signal").rows
    assert [r for r in signal if r["action"] == "open"]
    assert [r for r in signal if r["blocked"] == "cooldown"]
    assert [r for r in read_trace(run_dir, strategy_id, "fit").rows if r["valid"] is False]
    reasons = {r.exit_reason for r in read_run_result(run_dir).tables.audit_records}
    assert {"z_score_exit", "time_stop"} <= reasons
    snapshot = read_snapshot(snapshot_store, snapshot_id)
    closes = {(r["instrument"], r["session"]): r["close"] for r in snapshot.bars.to_pylist()}
    levels = read_trace(run_dir, strategy_id, "levels").rows
    for leg in sorted({str(r["instrument"]) for r in levels}):
        ex_sessions = [
            r["ex_session"] for r in snapshot.dividends.to_pylist() if r["instrument"] == leg
        ]
        assert ex_sessions, leg
        after = [
            (r[level_field], closes[(leg, r["session"])])
            for r in levels
            if r["instrument"] == leg
            and r[level_field] is not None
            and r["session"] >= min(ex_sessions)
        ]
        before = [
            (r[level_field], closes[(leg, r["session"])])
            for r in levels
            if r["instrument"] == leg
            and r[level_field] is not None
            and r["session"] < min(ex_sessions)
        ]
        assert before, leg
        # Before the first dividend the log total-return index is the log close, up to float
        # rounding (~1e-15; the tolerance leaves room for another order of operations). Any
        # other field, e.g. a cumulative residual return, is far from it.
        assert all(
            isinstance(level, float) and math.isclose(level, math.log(close), abs_tol=1e-9)
            for level, close in before
        ), leg
        # A dividend of the fixture moves the log index by more than 1e-4; float rounding by ~1e-15.
        assert [
            1
            for level, close in after
            # `level` is a float here (not None, above); isinstance narrows it for mypy.
            if isinstance(level, float) and abs(level - math.log(close)) > 1e-6
        ], leg


@_with_report_filters
@pytest.mark.usefixtures("restore_windtunnel_logger", "pdf_backend")
@pytest.mark.parametrize("name", sorted(REPORT_DEMOS))
def test_a_report_demo_writes_its_report(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    demo = REPO_ROOT / "demos" / f"{name}.py"
    spec = REPORT_DEMOS[name]
    refuse_network(monkeypatch)
    data_root = tmp_path / "data"
    data_root.mkdir()
    prepared = spec.prepare(demo, data_root, monkeypatch)
    monkeypatch.setenv("WINDTUNNEL_DATA", str(data_root))
    monkeypatch.chdir(tmp_path)
    snapshot_store = data_root / "snapshots"
    listings: list[list[str]] = []

    for outcome, how in (("new", "written"), ("reproduced", "reused, equal")):
        namespace = runpy.run_path(str(demo), run_name="__main__")
        output = capsys.readouterr().out
        # The pdf_backend fixture made `pdf` the caller's backend (#186).
        assert matplotlib.get_backend().lower() == "pdf"
        listings.append(sorted(p.name for p in snapshot_store.iterdir()))
        # Before the outcome, which a rebuilt snapshot would change as well.
        assert listings[-1] == listings[0]
        assert _printed(output, "run outcome") == outcome
        run_dir = Path(_printed(output, "run directory"))
        report = Path(_printed(output, "report"))
        assert report.parent == run_dir / "reports"
        assert report.is_file()
        _assert_trace_logged(data_root, run_dir, spec.trace, how)
        figures = [value for value in namespace.values() if isinstance(value, Figure)]
        for figure in figures:
            # Drawn on the figure's own canvas; the global backend stays as it is.
            figure.savefig(io.BytesIO(), format="png")
        # A demo that traces explains its run with figures (D24 on #220).
        assert figures or not spec.trace

    (snapshot_id,) = listings[0]
    assert read_snapshot(snapshot_store, snapshot_id).instruments == prepared
    runs = data_root / "runs"
    assert [p for p in runs.iterdir() if not p.name.startswith(".")] == [run_dir]
    assert not (runs / ".mismatch").exists()
    # The report is built from trades, not from a run that stayed flat.
    assert read_run_result(run_dir).tables.fills
    if spec.cells_check is not None:
        spec.cells_check(run_dir, namespace)
    elif spec.trace:
        _assert_the_trace_shows_the_cells(snapshot_store, snapshot_id, run_dir, spec.level_field)
    if spec.same_run_as is not None:
        reference = _load(REPO_ROOT / "demos" / f"{spec.same_run_as}.py")
        assert read_run_result(run_dir).run_config_id == run_config_id(
            reference.run_config(snapshot_id)
        )


def _weighted_slope(x: NDArray[np.float64], y: NDArray[np.float64]) -> float:
    """The slope of y on x over a fit's returns, oldest first, with decay half-life 126."""
    ages = np.arange(len(x) - 1, -1, -1)
    return float(np.polyfit(x, y, 1, w=np.sqrt(0.5 ** (ages / 126)))[0])


def _weighted_mean(points: NDArray[np.float64]) -> tuple[float, ...]:
    """The mean x and y over a fit's returns, oldest first, with decay half-life 126."""
    weights = 0.5 ** (np.arange(points.shape[1] - 1, -1, -1) / 126)
    return tuple(float(value) for value in points @ weights / weights.sum())


def _dots(collection: Artist) -> NDArray[np.float64]:
    """The x and y of a scatter, as rows."""
    assert isinstance(collection, PathCollection)
    return np.asarray(collection.get_offsets(), dtype=np.float64).T


def _line(artist: Line2D) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    return np.asarray(artist.get_xdata()), np.asarray(artist.get_ydata(), dtype=np.float64)


def _slope(artist: Line2D) -> float:
    assert isinstance(artist, AxLine)
    slope = artist.get_slope()
    assert slope is not None
    return float(slope)


def _through(artist: Line2D) -> tuple[float, float]:
    """The point an infinite line is drawn through."""
    assert isinstance(artist, AxLine)
    point = artist.get_xy1()
    assert point is not None
    x, y = point
    return float(x), float(y)


def test_the_factor_model_notebook_shows_its_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refuse_network(monkeypatch)
    data_root = tmp_path / "data"
    data_root.mkdir()
    prepared = _prepare_bank_snapshot(data_root, monkeypatch)
    monkeypatch.setenv("WINDTUNNEL_DATA", str(data_root))
    monkeypatch.chdir(tmp_path)
    for _ in range(2):
        shown = runpy.run_path(
            str(REPO_ROOT / "demos" / f"{FACTOR_MODEL_DEMO}.py"), run_name="__main__"
        )
        (snapshot,) = (data_root / "snapshots").iterdir()
        assert read_snapshot(data_root / "snapshots", snapshot.name).instruments == prepared
    assert not (data_root / "runs").exists()
    figures = [value for value in shown.values() if isinstance(value, Figure)]
    assert figures
    for figure in figures:
        figure.savefig(io.BytesIO(), format="png")
    _assert_the_model_and_its_panels(shown)
    _assert_one_day_and_all_days(shown)
    _assert_the_refits(shown)
    _assert_the_new_days(shown)
    _assert_the_years(shown)
    _assert_equal_weights(shown)


def _assert_the_model_and_its_panels(shown: dict[str, Any]) -> None:
    """Cells 1, 2, 6 and 7."""
    # Total returns: the fixture pays every ticker a dividend.
    closes = shown["market_data"].bars[BarField.CLOSE]
    total = shown["index"][-1] / shown["index"][0]
    assert (total > closes[-1] / closes[0] * 1.0001).all()
    for line, name in zip(shown["fig_prices"].axes[0].lines, ("PNC", "SPY", "XLF"), strict=True):
        level = shown["index"][:, shown["SERIES"].index(name)]
        assert _line(line)[1] == pytest.approx(100 * (level / level[0] - 1), abs=1e-9)
    # The model of PNC, not of another bank or with the factors swapped, and its weights.
    model, window = shown["model"], shown["window"]
    assert model.weights == pytest.approx(0.5 ** (np.arange(251, -1, -1) / 126), rel=1e-12)
    assert model.loadings[0] == pytest.approx(_BANK_LOADINGS["PNC"], abs=0.05)
    # Every line has the slope of its dots; those of panels 4 and 5 are the loadings, and the
    # distance to them the residual return.
    far_apart = [shown["window_of"](refit) for refit in shown["FAR_APART"]]
    for figure, windows in ((shown["fig_panels"], [window]), (shown["fig_far_apart"], far_apart)):
        for ax, (x, y) in zip(
            figure.axes[:3], (("SPY", "XLF"), ("SPY", "PNC"), ("XLF", "PNC")), strict=True
        ):
            for dots, returns in zip(ax.collections, windows, strict=True):
                assert _dots(dots) == pytest.approx(100 * returns[[x, y]].to_numpy().T, abs=1e-9)
        for ax in figure.axes:
            for dots, line in zip(ax.collections, ax.lines, strict=True):
                assert _slope(line) == pytest.approx(_weighted_slope(*_dots(dots)), rel=1e-6)
                assert _through(line) == pytest.approx(_weighted_mean(_dots(dots)), abs=1e-9)
    for ax, loading in zip(shown["fig_panels"].axes[3:], model.loadings[0], strict=True):
        x, y = _dots(ax.collections[0])
        assert _slope(ax.lines[0]) == pytest.approx(loading, rel=1e-9)
        assert y - loading * x == pytest.approx(100 * model.residual_returns[:, 0], abs=1e-9)
    # Adjacent refits: which days stay, drop out and come in, all in the newer fit's terms.
    for name, figure in (("Calm", shown["fig_calm"]), ("Covid", shown["fig_covid"])):
        before, after = (shown["window_of"](refit) for refit in shown["ADJACENT"][name])
        stays = after.index.isin(before.index)
        drops = ~before.index.isin(after.index)
        assert drops.sum() == (~stays).sum() > 0
        for ax, older, newer, slopes in zip(
            figure.axes,
            shown["panel_points"](before, after),
            shown["panel_points"](after, after),
            zip(shown["panel_slopes"](before), shown["panel_slopes"](after), strict=True),
            strict=True,
        ):
            expected = (
                (newer, stays),
                (older, drops),
                (newer, ~stays),
            )
            for dots, (points, mask) in zip(ax.collections, expected, strict=True):
                assert _dots(dots) == pytest.approx(
                    100 * np.array([values[mask] for values in points]), abs=1e-9
                )
            assert tuple(_slope(line) for line in ax.lines) == pytest.approx(slopes, rel=1e-9)
            for line, points in zip(ax.lines, (older, newer), strict=True):
                assert _through(line) == pytest.approx(
                    _weighted_mean(100 * np.array(points)), abs=1e-9
                )
        # The older fit's own terms would give other dots.
        own = shown["panel_points"](before, before)[4][0]
        assert abs(own - shown["panel_points"](before, after)[4][0]).max() > 1e-6


def _assert_one_day_and_all_days(shown: dict[str, Any]) -> None:
    """Cell 4: one residual return as a bar, a distance and a step; the parts of every day."""
    model, window = shown["model"], shown["window"]
    residuals = model.residual_returns[:, 0]
    day = int(np.argmax(abs(residuals)))  # DAY is None: the largest residual return
    assert shown["parts"].sum(axis=1).to_numpy() == pytest.approx(
        window["PNC"].to_numpy(), abs=1e-12
    )
    loadings = model.loadings[0]
    parts = {
        "constant": np.full(len(window), model.constants[0]),
        "SPY": loadings[0] * window["SPY"].to_numpy(),
        "XLF": loadings[1] * window["XLF"].to_numpy(),
        "residual return": residuals,
    }
    bars, panel_5, steps = shown["fig_day"].axes
    heights = [100 * part[day] for part in parts.values()]
    assert [bar.get_height() for bar in bars.patches] == pytest.approx([*heights, sum(heights)])
    assert [bar.get_y() for bar in bars.patches] == pytest.approx(
        [0, *np.cumsum(heights)[:-1], 0], abs=1e-9
    )
    names, values = zip(
        *(label.get_text().rsplit("\n", 1) for label in bars.get_xticklabels()), strict=True
    )
    assert names == ("constant", "SPY\npart", "XLF\npart", "residual\nreturn", "PNC")
    assert list(values) == [f"{height:+.2f}" for height in [*heights, sum(heights)]]
    assert bars.get_title() == f"PNC on {window.index[day]} (day {day})"
    (all_days,) = shown["fig_all_days"].axes
    sums = {"PNC": window["PNC"].to_numpy(), **parts}
    line_labels = [
        "PNC",
        "constant",
        f"SPY part ({loadings[0]:+.2f} \u00d7 SPY)",
        f"XLF part ({loadings[1]:+.2f} \u00d7 XLF)",
        "residual return",
    ]
    for line, label, values in zip(all_days.lines, line_labels, sums.values(), strict=True):
        assert line.get_label() == label
        assert _line(line)[1] == pytest.approx(100 * np.cumsum(values), abs=1e-9)
    assert _slope(panel_5.lines[0]) == pytest.approx(loadings[1], rel=1e-9)
    assert _through(panel_5.lines[0]) == pytest.approx(
        _weighted_mean(_dots(panel_5.collections[0])), abs=1e-9
    )
    x, y = _line(panel_5.lines[1])
    assert x.tolist() == pytest.approx([_dots(panel_5.collections[0])[0][day]] * 2, rel=1e-9)
    assert y[1] - y[0] == pytest.approx(100 * residuals[day], rel=1e-9)
    x, y = _line(steps.lines[1])
    assert list(x) == [window.index[day]] * 2
    assert y == pytest.approx(
        100 * np.array([residuals[:day].sum(), residuals[: day + 1].sum()]), abs=1e-9
    )


def _assert_equal_weights(shown: dict[str, Any]) -> None:
    """Cell 4's guard on the day, and `HALF_LIFE = None` (cell 0): every fit is the ordinary
    least-squares one."""
    window = shown["window"]
    for day in (-1, len(window)):
        with pytest.raises(ValueError, match=f"no day {day}: the window has 0 "):
            shown["show_day"](day)
    shown["fit"].__globals__["HALF_LIFE"] = None  # as if cell 0 said so
    model = shown["model_of"](window)
    assert model.weights.tolist() == [1.0] * len(window)
    design = np.column_stack([np.ones(len(window)), window[["SPY", "XLF"]].to_numpy()])
    ols, *_ = np.linalg.lstsq(design, window["PNC"].to_numpy())
    assert model.loadings[0] == pytest.approx(ols[1:], rel=1e-9)


def _assert_the_refits(shown: dict[str, Any]) -> None:
    """Cell 8: every refit's slopes, bands of two standard errors and R²."""
    refits, models = shown["REFITS"], list(shown["models"].values())
    simple = list(shown["market_only"].values())
    assert refits[0] == date(2015, 9, 30)
    assert refits[-1] == date(2025, 11, 28)
    loadings, others, constants, r_squared = shown["fig_slopes"].axes
    bands = (
        (loadings, 0, [(m.loadings[0, 0], m.loading_standard_errors[0, 0]) for m in simple]),
        (loadings, 1, [(m.loadings[0, 1], m.loading_standard_errors[0, 1]) for m in models]),
        (constants, 0, [(m.constants[0] * 25200, m.constant_standard_errors[0] * 25200)
                        for m in models]),
    )  # fmt: skip
    for ax, k, pairs in bands:
        center, error = np.array(pairs).T
        assert _line(ax.lines[k])[1] == pytest.approx(center, rel=1e-9)
        outline = pd.DataFrame(ax.collections[k].get_paths()[0].vertices).groupby(0)[1]
        assert outline.max().to_numpy() == pytest.approx(center + 2 * error, rel=1e-9)
        assert outline.min().to_numpy() == pytest.approx(center - 2 * error, rel=1e-9)
    slopes = np.array([shown["panel_slopes"](shown["window_of"](refit)) for refit in refits])
    for line, panel in zip(others.lines, (0, 2, 3), strict=True):
        assert _line(line)[1] == pytest.approx(slopes[:, panel], rel=1e-9)
    assert _line(r_squared.lines[0])[1] == pytest.approx([m.r_squared[0] for m in models])


def _assert_the_new_days(shown: dict[str, Any]) -> None:
    """Cells 9 and 10: the fit before a month explains it out of sample, the one at its end in
    sample; every session after the first refit belongs to one month."""
    days, refits = shown["days"], shown["REFITS"]
    assert list(days.index) == [s for s in shown["SESSIONS"] if refits[0] < s <= refits[-1]]
    assert (days.index > days["refit"]).all()
    for before, after in pairwise(refits):
        month = days[days["refit"] == before]
        market = month["PNC"] - month["PNC - SPY"]
        sector = month["PNC"] - month["PNC - XLF"]
        for column, refit in (("out of sample", before), ("in sample", after)):
            fit = shown["models"][refit]
            explained = fit.constants[0] + fit.loadings[0, 0] * market + fit.loadings[0, 1] * sector
            assert month[column].to_numpy() == pytest.approx(explained.to_numpy(), abs=1e-12)
        left = month["PNC"] - month["out of sample"]
        assert month["regression on both"].to_numpy() == pytest.approx(left.to_numpy(), abs=1e-12)
        only = shown["market_only"][before]
        left = month["PNC"] - only.constants[0] - only.loadings[0, 0] * market
        assert month["regression on SPY"].to_numpy() == pytest.approx(left.to_numpy(), abs=1e-12)
    for ax, column in zip(shown["fig_new_days"].axes, ("in sample", "out of sample"), strict=True):
        assert _dots(ax.collections[0]) == pytest.approx(
            100 * days[[column, "PNC"]].to_numpy().T, abs=1e-9
        )
        left = days["PNC"] - days[column]
        r_squared = 1 - (left**2).sum() / (len(days) * days["PNC"].var(ddof=0))
        assert ax.get_title() == f"{column}: R² {r_squared:.2f}"
    for method in shown["METHODS"]:
        volatility = 100 * np.sqrt(252) * days.groupby("refit")[method].std(ddof=1)
        assert shown["monthly"][method].tolist() == pytest.approx(volatility.tolist(), rel=1e-9)


def _assert_the_years(shown: dict[str, Any]) -> None:
    """Cell 11: XLF is SPY plus noise in the fixture, so on SPY alone a loading is the sum of
    both; every dot is a year against the next."""
    for k, (ax, table) in enumerate(
        zip(shown["fig_last"].axes, shown["yearly"].values(), strict=True)
    ):
        for bank, (on_market, on_sector) in _BANK_LOADINGS.items():
            known = (on_market + on_sector, on_sector)[k]
            assert table[bank].tolist() == pytest.approx([known] * 11, abs=0.2)
        *banks, fitted, _ = ax.lines
        this_year = np.concatenate([_line(line)[0] for line in banks])
        next_year = np.concatenate([_line(line)[1] for line in banks])
        assert this_year.tolist() == table.iloc[:-1].T.to_numpy().ravel().tolist()
        assert next_year.tolist() == table.iloc[1:].T.to_numpy().ravel().tolist()
        assert _slope(fitted) == pytest.approx(np.polyfit(this_year, next_year, 1)[0], rel=1e-9)


@pytest.mark.parametrize(
    "name", ["residual_pairs_trading_explained", "residual_pairs_trading_report"]
)
def test_the_factor_pair_fixture_drives_each_leg_by_its_factors(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each leg of the prepared snapshot loads on SPY and XLF as `synthetic_factor_pair_bars`
    builds the first and the second leg (#276): an OLS fit of its log returns, with a
    constant, recovers its loadings."""
    demo = REPO_ROOT / "demos" / f"{name}.py"
    REPORT_DEMOS[name].prepare(demo, tmp_path, monkeypatch)
    # The tickers are literals on purpose, not `_factor_pair_roles`: a fault there must not pass.
    store = tmp_path / "scratch-snapshots"
    (snapshot_id,) = (p.name for p in store.iterdir())
    bars = read_snapshot(store, snapshot_id).bars.to_pandas()
    closes = bars.pivot(index="session", columns="instrument", values="close")
    returns = closes.astype(float).map(math.log).diff().dropna()
    factors = np.column_stack([np.ones(len(returns)), returns["SPY"], returns["XLF"]])
    for leg, loadings in zip(("V", "MA"), LOADINGS, strict=True):
        fitted = np.linalg.lstsq(factors, returns[leg].to_numpy(), rcond=None)[0][1:]
        assert fitted == pytest.approx(loadings, abs=0.25), leg
