"""The factor attribution of the hedge estimation runs (research/02-hedge-estimation/).

Known-answer tests on synthetic prices: each scenario builds the stock's prices interval by
interval so that, on the intervals its position uses, the stock's simple return is exactly
its loadings times the factors' returns (plus a known idiosyncratic return where a test
says so). The factor PnL then equals the trading PnL, and the residual PnL is known. One test
runs the strategy through `run()` on the synthetic snapshot of the pair selection tests and
checks that the parts add up to the run's trading PnL.
"""

from __future__ import annotations

import dataclasses
import importlib
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest

from tests.synthetic_snapshots import build_snapshot
from tests.test_pair_selection import (
    CLOSES,
    ELIGIBLE,
    FACTOR,
    SESSIONS,
    config,
    params,
    selection,
)
from windtunnel.analysis import read_equity_curve, read_performance_metrics
from windtunnel.engine import data_view, load_market_data
from windtunnel.kernel import (
    AllocationKind,
    AllocationOutcome,
    AllocationRow,
    Instrument,
    ResultTables,
    Session,
)
from windtunnel.persistence import read_run_result
from windtunnel.run import resolve_data_root, run
from windtunnel.snapshot import Bar, read_snapshot
from windtunnel.strategy_interface import BarField

RESEARCH = Path(__file__).resolve().parents[1] / "research" / "02-hedge-estimation"
BREAKEVEN = Path(__file__).resolve().parents[1] / "research" / "01-breakeven-cost"

A, B, MKT, SEC1, SEC2 = (Instrument(i) for i in ("A", "B", "MKT", "SEC1", "SEC2"))
DAYS = tuple(Session(date(2026, 3, d)) for d in (2, 3, 4, 5, 6, 9, 10, 11, 12))
BETA = {MKT: 1.2, SEC1: 0.5}
# Allocation prices are stored at scale 6: up to 10 shares x 5e-7 of rounding per fill.
FILL_ROUNDING = 1e-5


@pytest.fixture
def am(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(RESEARCH))
    return importlib.import_module("attribution_metrics")


def factor_prices() -> tuple[dict[Instrument, np.ndarray], dict[Instrument, np.ndarray]]:
    """Opens and closes of the factors over `DAYS`, from seeded random returns."""
    rng = np.random.default_rng(7)
    opens, closes = {}, {}
    for k, f in enumerate((MKT, SEC1, SEC2)):
        close = 100.0 * np.cumprod(1 + rng.normal(0, 0.01, len(DAYS)))
        opens[f] = close * (1 + rng.normal(0, 0.004, len(DAYS)))
        closes[f] = close * (1 + 0.001 * k)
    return opens, closes


def stock(
    intervals: dict[int, str],
    beta: dict[Instrument, float],
    opens: dict[Instrument, np.ndarray],
    closes: dict[Instrument, np.ndarray],
    idiosyncratic: dict[int, float] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """A stock's opens and closes over `DAYS`, built session by session so that the
    interval `intervals[t]` of session t has the simple return beta x factor returns (+
    `idiosyncratic[t]`): "cc" sets the close from the previous close, "co" the open from
    the previous close, "oc" the close from the open, "co+oc" both."""
    idiosyncratic = idiosyncratic or {}
    o, c = np.full(len(DAYS), 50.0), np.full(len(DAYS), 50.0)

    def ret(t: int, start: str, end: str) -> float:
        def at(f: Instrument, when: str, row: int) -> float:
            return float((opens if when == "o" else closes)[f][row])

        return sum(
            b * (at(f, end, t) / at(f, start, t - 1 if start == "c" else t) - 1)
            for f, b in beta.items()
        )

    for t in range(1, len(DAYS)):
        kind = intervals.get(t, "")
        o[t] = c[t - 1] * 1.001
        c[t] = c[t - 1] * 1.002
        e = idiosyncratic.get(t, 0.0)
        if kind == "cc":
            c[t] = c[t - 1] * (1 + ret(t, "c", "c") + e)
        if kind in ("co", "co+oc"):
            o[t] = c[t - 1] * (1 + ret(t, "c", "o") + e)
        if kind in ("oc", "co+oc"):
            c[t] = o[t] * (1 + ret(t, "o", "c"))
    return o, c


def make_prices(am: Any, stocks: dict[Instrument, tuple[np.ndarray, np.ndarray]]) -> Any:
    opens, closes = factor_prices()
    instruments = [*stocks, MKT, SEC1, SEC2]
    o = np.column_stack([stocks[i][0] if i in stocks else opens[i] for i in instruments])
    c = np.column_stack([stocks[i][1] if i in stocks else closes[i] for i in instruments])
    return am.Prices(DAYS, {i: k for k, i in enumerate(instruments)}, o, c)


def allocation(
    intent: str, instrument: Instrument, row: int, quantity: int, price: float
) -> AllocationRow:
    return AllocationRow(
        strategy_id="s",
        intent_id=intent,
        session=DAYS[row - 1],
        instrument=instrument,
        kind=AllocationKind.MARKET,
        quantity=quantity,
        order_id=1,
        fill_session=DAYS[row],
        outcome=AllocationOutcome.FILLED,
        expiry_reason=None,
        price=Decimal(str(round(price, 6))),
        commission_share=Decimal("0.00"),
    )


def tables_of(rows: list[AllocationRow]) -> ResultTables:
    return ResultTables(
        ledger_cash=(),
        ledger_positions=(),
        cost_lines=(),
        dividend_lines=(),
        orders=(),
        fills=(),
        audit_records=(),
        audit_legs=(),
        allocations=tuple(rows),
    )


def trading_pnl(prices: Any, rows: list[AllocationRow]) -> float:
    """Realized plus unrealized PnL at the last session's mark, from the fills."""
    marks = prices.marks()[-1]
    cash = 0.0
    for r in rows:
        assert r.price is not None
        cash -= r.quantity * float(r.price)
    held: dict[Instrument, int] = {}
    for r in rows:
        held[r.instrument] = held.get(r.instrument, 0) + r.quantity
    return cash + float(sum(q * marks[prices.columns[i]] for i, q in held.items()))


def test_a_held_position_with_factor_returns_only_has_no_residual(am: Any) -> None:
    # Entry at the open of session 1, held through session 4, exit at the open of session 5.
    opens, closes = factor_prices()
    intervals = {1: "oc", 2: "cc", 3: "cc", 4: "cc", 5: "co"}
    o, c = stock(intervals, BETA, opens, closes)
    prices = make_prices(am, {A: (o, c)})
    rows = [allocation("i1", A, 1, 10, o[1]), allocation("i1", A, 5, -10, o[5])]
    result = am.attribute_run(tables_of(rows), prices, {"i1": {A: BETA}})
    assert np.allclose(result.residual, 0, atol=FILL_ROUNDING)
    assert np.all(result.remainder == 0)
    assert result.factor.sum() == pytest.approx(10 * (o[5] - o[1]), abs=FILL_ROUNDING)
    assert result.factor.sum() == pytest.approx(trading_pnl(prices, rows), abs=1e-4)


def test_an_idiosyncratic_return_goes_to_the_residual(am: Any) -> None:
    opens, closes = factor_prices()
    intervals = {1: "oc", 2: "cc", 3: "cc", 4: "cc", 5: "co"}
    o, c = stock(intervals, BETA, opens, closes, idiosyncratic={3: 0.02})
    prices = make_prices(am, {A: (o, c)})
    rows = [allocation("i1", A, 1, 10, o[1]), allocation("i1", A, 5, -10, o[5])]
    result = am.attribute_run(tables_of(rows), prices, {"i1": {A: BETA}})
    expected = np.zeros(len(DAYS))
    expected[3] = 10 * c[2] * 0.02
    assert np.allclose(result.residual[:, 0], expected, atol=FILL_ROUNDING)


def test_fill_sessions_use_the_factor_return_of_the_same_interval(am: Any) -> None:
    # Session 1: buy 10 at the open (open to close). Session 3: sell 4, keep 6 (kept part
    # close to close, removed part close to open). Session 4: flip from 6 to -5 (removed
    # close to open, added open to close). Session 6: buy back 5 at the open (close to open).
    opens, closes = factor_prices()
    intervals = {1: "oc", 2: "cc", 4: "co+oc", 5: "cc", 6: "co"}
    o, c = stock(intervals, BETA, opens, closes)
    # Session 3 needs the close to close and the close to open return at once.
    beta_cc = sum(b * (closes[f][3] / closes[f][2] - 1) for f, b in BETA.items())
    beta_co = sum(b * (opens[f][3] / closes[f][2] - 1) for f, b in BETA.items())
    o[3], c[3] = c[2] * (1 + beta_co), c[2] * (1 + beta_cc)
    o[4] = c[3] * (1 + sum(b * (opens[f][4] / closes[f][3] - 1) for f, b in BETA.items()))
    c[4] = o[4] * (1 + sum(b * (closes[f][4] / opens[f][4] - 1) for f, b in BETA.items()))
    c[5] = c[4] * (1 + sum(b * (closes[f][5] / closes[f][4] - 1) for f, b in BETA.items()))
    o[6] = c[5] * (1 + sum(b * (opens[f][6] / closes[f][5] - 1) for f, b in BETA.items()))
    prices = make_prices(am, {A: (o, c)})
    rows = [
        allocation("i1", A, 1, 10, o[1]),
        allocation("i1", A, 3, -4, o[3]),
        allocation("i1", A, 4, -11, o[4]),
        allocation("i1", A, 6, 5, o[6]),
    ]
    result = am.attribute_run(tables_of(rows), prices, {"i1": {A: BETA}})
    assert np.allclose(result.residual, 0, atol=FILL_ROUNDING)
    assert np.all(result.remainder == 0)
    assert result.factor.sum() == pytest.approx(trading_pnl(prices, rows), abs=1e-4)
    # Session 3 by hand: 6 shares close to close, 4 shares close to open.
    assert result.factor[3, 0] == pytest.approx(6 * c[2] * beta_cc + 4 * c[2] * beta_co)


def test_a_missing_factor_open_puts_that_leg_and_session_in_the_remainder(am: Any) -> None:
    opens, closes = factor_prices()
    intervals = {1: "oc", 2: "cc", 3: "cc", 4: "cc", 5: "co"}
    o, c = stock(intervals, BETA, opens, closes)
    prices = make_prices(am, {A: (o, c)})
    prices.opens[5, prices.columns[SEC1]] = np.nan
    rows = [allocation("i1", A, 1, 10, o[1]), allocation("i1", A, 5, -10, o[5])]
    result = am.attribute_run(tables_of(rows), prices, {"i1": {A: BETA}})
    expected = np.zeros(len(DAYS))
    expected[5] = 10 * (o[5] - c[4])
    assert np.allclose(result.remainder[:, 0], expected)
    assert result.factor[5, 0] == 0 and result.residual[5, 0] == pytest.approx(0)
    assert np.allclose(result.residual, 0, atol=FILL_ROUNDING)
    parts = result.factor + result.residual + result.remainder
    assert parts.sum() == pytest.approx(trading_pnl(prices, rows), abs=1e-4)


def test_a_missing_stock_bar_puts_its_sessions_in_the_remainder(am: Any) -> None:
    # No bar of A in session 3: sessions 3 (no close) and 4 (no previous close) cannot be
    # attributed; the price move over both lands in session 4.
    opens, closes = factor_prices()
    o, c = stock({1: "oc", 2: "cc", 5: "cc", 6: "co"}, BETA, opens, closes)
    o[3] = c[3] = np.nan
    prices = make_prices(am, {A: (o, c)})
    rows = [allocation("i1", A, 1, 10, o[1]), allocation("i1", A, 6, -10, o[6])]
    result = am.attribute_run(tables_of(rows), prices, {"i1": {A: BETA}})
    assert np.flatnonzero(result.remainder[:, 0]).tolist() == [4]
    assert result.remainder[4, 0] == pytest.approx(10 * (c[4] - c[2]))
    parts = result.factor + result.residual + result.remainder
    assert parts.sum() == pytest.approx(trading_pnl(prices, rows), abs=1e-4)


def test_a_position_open_at_the_end_is_valued_at_the_last_mark(am: Any) -> None:
    opens, closes = factor_prices()
    o, c = stock({1: "oc", **dict.fromkeys(range(2, len(DAYS)), "cc")}, BETA, opens, closes)
    prices = make_prices(am, {A: (o, c)})
    rows = [allocation("i1", A, 1, -7, o[1])]
    result = am.attribute_run(tables_of(rows), prices, {"i1": {A: BETA}})
    assert np.allclose(result.residual, 0, atol=FILL_ROUNDING)
    assert result.factor.sum() == pytest.approx(-7 * (c[-1] - o[1]), abs=FILL_ROUNDING)


def test_net_sector_exposure_adds_the_absolute_exposure_of_each_sector(am: Any) -> None:
    # Intent i1: long A (sector SEC1), short B (sector SEC2), equal values, both market
    # loading 1: no net market exposure, but sector exposures do not offset.
    o = np.full(len(DAYS), 20.0)
    prices = make_prices(am, {A: (o, o.copy()), B: (o.copy(), o.copy())})
    loadings = {"i1": {A: {MKT: 1.0, SEC1: 1.0}, B: {MKT: 1.0, SEC2: 1.0}}}
    rows = [allocation("i1", A, 1, 100, 20.0), allocation("i1", B, 1, -100, 20.0)]
    result = am.attribute_run(tables_of(rows), prices, loadings)
    net_market, net_sector = am.exposure_ratios(result, [MKT], [SEC1, SEC2])
    assert len(net_market) == len(DAYS) - 1
    assert np.allclose(net_market, 0)
    assert np.allclose(net_sector, 1.0)
    assert np.allclose(result.gross[1:], 4000.0)


def test_gross_exposure_nets_the_positions_of_intents_per_instrument(am: Any) -> None:
    o = np.full(len(DAYS), 20.0)
    prices = make_prices(am, {A: (o, o.copy())})
    loadings = {"i1": {A: {MKT: 1.0}}, "i2": {A: {MKT: 1.0}}}
    rows = [allocation("i1", A, 1, 100, 20.0), allocation("i2", A, 2, -60, 20.0)]
    result = am.attribute_run(tables_of(rows), prices, loadings)
    assert result.gross.tolist() == [0.0, 2000.0, *[800.0] * (len(DAYS) - 2)]
    net_market, _ = am.exposure_ratios(result, [MKT], [])
    assert np.allclose(net_market, 1.0)


def test_the_variance_shares_of_parts_add_up_to_one(am: Any) -> None:
    rng = np.random.default_rng(3)
    factor, residual = rng.normal(size=24), rng.normal(size=24)
    total = factor + residual
    assert am.variance_share(total, total) == pytest.approx(1.0)
    shares = am.variance_share(factor, total) + am.variance_share(residual, total)
    assert shares == pytest.approx(1.0)
    # A part uncorrelated with the rest: its share is its own variance over the total's.
    x = np.array([1.0, -1.0, 1.0, -1.0])
    y = np.array([1.0, 1.0, -1.0, -1.0])
    assert am.variance_share(x, x + y) == pytest.approx(0.5)


def test_monthly_sums_refuse_a_value_outside_the_months(am: Any) -> None:
    months = np.array([0, 0, 1, -1])
    assert am.monthly(np.array([1.0, 2.0, 3.0, 0.0]), months, 2).tolist() == [3.0, 3.0]
    with pytest.raises(ValueError):
        am.monthly(np.array([1.0, 2.0, 3.0, 4.0]), months, 2)


def test_the_monthly_notional_of_an_intent_leaves_out_crosses(am: Any) -> None:
    crossed = allocation("i2", A, 2, -3, 21.0)
    crossed = dataclasses.replace(crossed, kind=AllocationKind.CROSSED)
    rows = [allocation("i1", A, 1, 10, 20.0), crossed, allocation("i1", A, 6, -4, 22.0)]
    found = am.intent_notional_by_month(
        tables_of(rows), {A: Decimal("25")}, ["2026-03"], lambda s: s.strftime("%Y-%m")
    )
    assert found["i1"].tolist() == [200.0 + 88.0 + 150.0]
    assert found["i2"].tolist() == [75.0]


# --- through run(): the parts add up to the run's trading PnL -------------------------------


@pytest.fixture(scope="module")
def design_run(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """A run of the pair selection design with opens apart from closes, and a gap in ZZ's
    bars, so that fill sessions and missing prices both occur."""
    root = tmp_path_factory.mktemp("attribution") / "data"
    rng = np.random.default_rng(11)
    closes = {name: series.copy() for name, series in CLOSES.items()}
    closes["ZZ"][120:122] = np.nan
    bars = []
    for name, series in closes.items():
        gaps = rng.normal(0, 0.003, len(series))
        for k, (session, close) in enumerate(zip(SESSIONS, series.tolist(), strict=True)):
            if np.isfinite(close):
                open_ = close * (1 + gaps[k])
                bars.append(
                    Bar(Instrument(name), session, open_, max(open_, close), min(open_, close),
                        close, 1000.0)
                )  # fmt: skip
    snapshot_id = build_snapshot(root / "snapshots", SESSIONS, bars)
    strategy_params = params(pair_selection=selection(max_p_value="1.0", max_pairs=3))
    run_dir = run(config(snapshot_id, strategy_params), data_root=root).run_dir
    return root, run_dir


def test_the_parts_add_up_to_the_trading_pnl_of_a_run(
    am: Any, monkeypatch: pytest.MonkeyPatch, design_run: tuple[Path, Path]
) -> None:
    monkeypatch.syspath_prepend(str(RESEARCH))
    monkeypatch.syspath_prepend(str(BREAKEVEN))
    hm = importlib.import_module("hedge_metrics")
    bm = importlib.import_module("breakeven_metrics")
    root, run_dir = design_run
    tables = read_run_result(run_dir).tables
    resolved = resolve_data_root(root)
    (snapshot_dir,) = resolved.snapshot_store.iterdir()
    snapshot = read_snapshot(resolved.snapshot_store, snapshot_dir.name)
    instruments = tuple(Instrument(i) for i in sorted((*ELIGIBLE, FACTOR)))
    market = load_market_data(snapshot, instruments, SESSIONS[0], SESSIONS[199])
    view = data_view(market, market.sessions[-1])
    prices = am.Prices(
        view.sessions,
        {i: k for k, i in enumerate(instruments)},
        view.bars(BarField.OPEN, instruments),
        view.bars(BarField.CLOSE, instruments),
    )
    loadings = {}
    for record in hm.opened_intents(tables):
        reference = hm.parse_reference(record.strategy_reference)
        loadings[record.intent_id] = reference.loadings
    assert len(loadings) >= 5
    result = am.attribute_run(tables, prices, loadings)

    g = read_performance_metrics(run_dir).total_net_pnl
    trading = bm.pnl_split(tables, g).trading
    # The ledger rounds each fill's trade value to cents; with that rounding the parts add
    # up to the trading PnL, up to the scale 6 rounding of the marks.
    rounding = am.cash_rounding(tables, view.sessions)
    assert 0 < np.abs(rounding).sum() <= 0.005 * len(tables.fills)
    parts = result.factor.sum(axis=1) + result.residual.sum(axis=1) + result.remainder.sum(axis=1)
    parts = parts + rounding
    assert parts.sum() == pytest.approx(float(trading), abs=1e-3)

    def month_of(session: Session) -> str:
        return session.strftime("%Y-%m")

    series = bm.monthly_series(tables, read_equity_curve(run_dir), Decimal("100000.00"))
    months = am.month_index(view.sessions, series.months, month_of)
    found = am.monthly(parts, months, len(series.months))
    assert np.allclose(found, [float(x) for x in series.g], atol=1e-3)  # no borrow, dividends
    # The remainder comes only from ZZ's gap: its rows and the session after it.
    zz_rows = {SESSIONS.index(s) for s in view.sessions[120:123]}
    assert set(np.flatnonzero(result.remainder.any(axis=1)).tolist()) <= zz_rows
    assert np.abs(result.factor).sum() > 0 and np.abs(result.residual).sum() > 0


def test_a_leg_without_loadings_is_refused(am: Any) -> None:
    o = np.full(len(DAYS), 20.0)
    prices = make_prices(am, {A: (o, o.copy()), B: (o.copy(), o.copy())})
    rows = [allocation("i1", A, 1, 10, 20.0), allocation("i1", B, 1, -10, 20.0)]
    am.attribute_run(tables_of(rows), prices, {"i1": {A: BETA, B: BETA}})  # positive control
    with pytest.raises(ValueError, match="no loadings for its leg B"):
        am.attribute_run(tables_of(rows), prices, {"i1": {A: BETA}})


def test_dated_amounts_are_summed_by_month_and_refused_outside_them(am: Any) -> None:
    def month_of(session: Session) -> str:
        return session.strftime("%Y-%m")

    lines = [(DAYS[0], Decimal("1.50")), (DAYS[1], Decimal("2.25"))]
    found = am.lines_by_month(lines, ["2026-02", "2026-03"], month_of)
    assert found == (Decimal(0), Decimal("3.75"))
    with pytest.raises(ValueError):
        am.lines_by_month(lines, ["2026-02"], month_of)
