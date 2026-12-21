"""The breakeven research: its grid and its metrics (research/01-breakeven-cost/).

The research directory is no package: its modules are imported with the directory on
`sys.path`. The hand cases are invented; every expected value below is derived by hand in
its comment. The notebook itself needs the real snapshot and the stored runs of the sweep,
so no test executes it.
"""

from __future__ import annotations

import dataclasses
import importlib
import pickle
from collections import Counter
from concurrent.futures import Future
from datetime import date
from decimal import Decimal
from itertools import product
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest

from tests.cost_configs import borrow, commission, slippage
from tests.synthetic_snapshots import build_snapshot
from tests.test_intent_book_feedback import (
    PASS_THROUGH,
    S1,
    S3,
    S5,
    SESSIONS,
    bar,
    close,
    equal_size,
    make_config,
    open_,
)
from windtunnel.analysis import EquityCurveRow, TradeRow, read_equity_curve
from windtunnel.components.commission import IbkrFixed
from windtunnel.kernel import (
    AllocationKind,
    AuditLegRow,
    AuditRecordRow,
    CostKind,
    CostLineRow,
    DividendLineRow,
    FateKind,
    FillRow,
    Instrument,
    LedgerCashRow,
    LedgerPositionRow,
    Lifecycle,
    OrderRow,
    OrderStatus,
    PriceField,
    RefitSchedule,
    ResultTables,
    Session,
    SplitFactors,
)
from windtunnel.persistence import read_run_result
from windtunnel.run import run, run_config_id

RESEARCH = Path(__file__).resolve().parents[1] / "research" / "01-breakeven-cost"


@pytest.fixture
def sweep(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(RESEARCH))
    return importlib.import_module("breakeven_sweep")


@pytest.fixture
def metrics(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(RESEARCH))
    return importlib.import_module("breakeven_metrics")


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


def d(*parts: int) -> Session:
    return Session(date(*parts))


def thaw(value: Any) -> Any:
    if isinstance(value, tuple):
        return [thaw(v) for v in value]
    if hasattr(value, "items"):
        return {k: thaw(v) for k, v in value.items()}
    return value


# --- the grid ---------------------------------------------------------------------------


def test_the_grid_has_72_distinct_configs_that_normalize(sweep: Any) -> None:
    configs = sweep.grid(sweep.load_base_config())
    assert len(configs) == 72
    assert len({run_config_id(config) for _, config in configs}) == 72


def test_the_grid_values_follow_the_preregistration(sweep: Any) -> None:
    # Per formation F: z window = round(F / 4), factor half-life = round(F / 4), z half-life
    # = round(z window / 4); minimum observations are shares of the window rounded down:
    # factor F * 250 // 252, hedge F * 125 // 126, z-score z * 100 // 126.
    expected = {
        126: (32, 32, 8, 125, 125, 25),
        252: (63, 63, 16, 250, 250, 50),
        504: (126, 126, 32, 500, 500, 100),
    }
    seen: Counter[tuple[int, str, str, str, str]] = Counter()
    for point, config in sweep.grid(sweep.load_base_config()):
        (entry,) = config.strategies
        params = thaw(entry.params)
        window, factor_hl, z_hl, factor_min, hedge_min, z_min = expected[point.formation]
        factor, hedge, z = params["factor_model"], params["hedge"], params["z_score"]
        assert (factor["lookback"], hedge["lookback"], z["lookback"]) == (
            point.formation,
            point.formation,
            window,
        )
        assert (factor["min_observations"], hedge["min_observations"]) == (factor_min, hedge_min)
        assert z["min_observations"] == z_min
        assert factor["kind"] == point.factor_kind
        assert z["kind"] == point.z_kind
        assert factor.get("half_life") == (factor_hl if point.factor_kind == "wls" else None)
        assert z.get("half_life") == (z_hl if point.z_kind == "ewm" else None)
        seen[
            (point.formation, point.factor_kind, point.z_kind, point.entry_z, point.max_p_value)
        ] += 1
    assert set(seen) == set(
        product(
            (126, 252, 504), ("wls", "ols"), ("ewm", "rolling"), ("1", "1.5", "2"), ("0.05", "1.0")
        )
    )
    assert set(seen.values()) == {1}


def test_the_grid_differs_from_the_base_only_where_planned(sweep: Any) -> None:
    base = sweep.load_base_config()
    (base_entry,) = base.strategies
    base_params = thaw(base_entry.params)
    for point, config in sweep.grid(base):
        (entry,) = config.strategies
        params = thaw(entry.params)
        assert entry.refit_schedule is RefitSchedule.LAST_SESSION_OF_MONTH
        assert [c["kind"] for c in params["entry_conditions"]] == ["z_threshold", "z_reversal"]
        assert params["entry_conditions"][0]["entry_z"] == point.entry_z
        assert params["entry_conditions"][1] == base_params["entry_conditions"][1]
        assert params["pair_selection"]["max_p_value"] == point.max_p_value
        assert params["pair_selection"]["max_pairs"] == 45
        rest = {
            k: v
            for k, v in params.items()
            if k not in ("factor_model", "hedge", "z_score", "entry_conditions", "pair_selection")
        }
        base_rest = {
            k: v
            for k, v in base_params.items()
            if k not in ("factor_model", "hedge", "z_score", "entry_conditions", "pair_selection")
        }
        assert rest == base_rest
        pair_rest = {
            k: v
            for k, v in params["pair_selection"].items()
            if k not in ("max_p_value", "max_pairs")
        }
        base_pair_rest = {
            k: v
            for k, v in base_params["pair_selection"].items()
            if k not in ("max_p_value", "max_pairs")
        }
        assert pair_rest == base_pair_rest
        assert dict(config.risk_manager.params) == {
            "max_gross_exposure": "100000000",
            "max_intent_gross_notional": base.risk_manager.params["max_intent_gross_notional"],
        }
        assert set(config.commission.params.values()) == {"0"}
        assert dict(config.slippage.params) == {"bps": "0"}
        same = dataclasses.replace(
            config,
            period_start=base.period_start,
            strategies=base.strategies,
            risk_manager=base.risk_manager,
            commission=base.commission,
            slippage=base.slippage,
        )
        assert same == base
        assert config.period_start == date(2012, 1, 3)


def test_the_cost_run_has_the_base_commission_and_three_bps(sweep: Any) -> None:
    base = sweep.load_base_config()
    items = sweep.run_items(base)
    assert len(items) == 73
    cost = items[-1]
    assert cost.role == "d8_cost"
    assert cost.config.commission == base.commission
    assert dict(cost.config.slippage.params) == {"bps": "3"}
    (zero,) = [i for i in items if i.point == cost.point and i.role == "grid"]
    assert (
        dataclasses.replace(
            cost.config, commission=zero.config.commission, slippage=zero.config.slippage
        )
        == zero.config
    )


def test_a_worker_rebuilds_the_run_config_from_what_it_is_sent(sweep: Any) -> None:
    # A run config does not pickle (it holds read-only mappings), so the pool sends the
    # label, the grid point and the cost flag; the rebuilt run config must be the item's.
    base = sweep.load_base_config()
    for item in sweep.run_items(base):
        label, point, cost = pickle.loads(pickle.dumps(sweep.task_args(item)))
        assert label == item.label
        assert sweep.build_config(base, point, cost=cost) == item.config


def test_the_period_start_is_the_first_session_with_a_full_longest_window(sweep: Any) -> None:
    calendar = [date(2010, 1, 4).fromordinal(date(2010, 1, 4).toordinal() + i) for i in range(600)]
    assert sweep.common_period_start(calendar, 504) == calendar[504]
    assert sweep.common_period_start(calendar, 504) != calendar[503]


def test_the_index_refuses_a_run_config_id_that_does_not_match_the_grid(
    sweep: Any, tmp_path: Path
) -> None:
    base = sweep.load_base_config()
    rows = [
        sweep.IndexRow(i.label, i.point, i.role, run_config_id(i.config), "r" * 64)
        for i in sweep.run_items(base)
    ]
    path = tmp_path / "index.csv"
    sweep.write_index(path, rows)
    sweep.check_index(sweep.read_index(path), base)
    edited = [dataclasses.replace(rows[5], run_config_id="0" * 64), *rows[:5], *rows[6:]]
    sweep.write_index(path, edited)
    with pytest.raises(ValueError, match=rows[5].label):
        sweep.check_index(sweep.read_index(path), base)


# --- hand case 1: notional, months, commission ------------------------------------------

AAA, BBB, CCC = Instrument("AAA"), Instrument("BBB"), Instrument("CCC")
JAN4, FEB1, JAN31, FEB29 = d(2012, 1, 4), d(2012, 2, 1), d(2012, 1, 31), d(2012, 2, 29)


def fill_row(
    fill_id: int, session: Session, instrument: Instrument, quantity: int, ref: str, fill: str
) -> FillRow:
    return FillRow(fill_id, fill_id, session, instrument, quantity, Decimal(ref), Decimal(fill))


# Fills: January AAA +10 at 100 (fill price 100.05), BBB -20 at 50; February (first
# session) AAA -10 at 110, BBB +20 at 52, CCC -1 at 40. CCC -1 stays open, mark 41.
# N_fills = 10*100 + 20*50 + 10*110 + 20*52 + 1*40 = 4180; N_terminal = 41; N = 4221.
FILLS = (
    fill_row(1, JAN4, AAA, 10, "100", "100.05"),
    fill_row(2, JAN4, BBB, -20, "50", "50"),
    fill_row(3, FEB1, AAA, -10, "110", "110"),
    fill_row(4, FEB1, BBB, 20, "52", "52"),
    fill_row(5, FEB1, CCC, -1, "40", "40"),
)


def hand_tables(fills: tuple[FillRow, ...] = FILLS) -> ResultTables:
    orders = tuple(
        OrderRow(
            f.order_id,
            JAN31 if f.session == FEB1 else f.session,
            f.instrument,
            f.quantity,
            f.session,
            PriceField.OPEN,
            OrderStatus.FILLED,
            None,
        )
        for f in fills
    )
    return ResultTables(
        ledger_cash=(LedgerCashRow(JAN31, Decimal("0")), LedgerCashRow(FEB29, Decimal("0"))),
        ledger_positions=(
            LedgerPositionRow(JAN31, AAA, 10, Decimal("101"), False),
            LedgerPositionRow(FEB29, CCC, -1, Decimal("41"), False),
        ),
        cost_lines=(),
        dividend_lines=(),
        orders=orders,
        fills=fills,
        audit_records=(),
        audit_legs=(),
        allocations=(),
    )


def test_traded_notional_counts_absolute_reference_notional_and_open_positions(
    metrics: Any,
) -> None:
    n = metrics.traded_notional(hand_tables())
    assert n == Decimal("4221")
    # BE = 60 / 4221 * 10^4 = 142.1464108... bps. Without the terminal term it is
    # 143.5407, with signed quantities N = -100 + ..., with fill prices N changes by 0.5.
    assert float(metrics.breakeven_bps(Decimal("60"), n)) == pytest.approx(142.1464108031272)


def test_monthly_series_sum_to_the_totals(metrics: Any) -> None:
    equity = (
        EquityCurveRow(d(2012, 1, 20), Decimal("100500"), None),
        EquityCurveRow(JAN31, Decimal("100010"), None),
        EquityCurveRow(FEB1, Decimal("100200"), None),
        EquityCurveRow(FEB29, Decimal("100060"), None),
    )
    series = metrics.monthly_series(hand_tables(), equity, Decimal("100000"))
    # G_m: January 100010 - 100000 = 10, February 100060 - 100010 = 50.
    # N_m: January 10 * 100 + 20 * 50 = 2000; February 2180 + terminal 41 = 2221. The
    # February fills come from decisions on 31 January and count in February.
    assert series.months == ("2012-01", "2012-02")
    assert series.g == (Decimal("10"), Decimal("50"))
    assert series.n == (Decimal("2000"), Decimal("2221"))


def test_commission_cost_uses_the_component_on_each_fill(metrics: Any) -> None:
    ibkr = IbkrFixed(
        {
            "per_share": "0.005",
            "min_per_order": "1.00",
            "max_pct_of_trade_value": "0.01",
            "sec_fee_rate_on_sale_value": "0",
            "taf_rate_per_share_sold": "0",
            "taf_max_per_trade": "0",
            "cat_rate_per_share": "0",
        }
    )
    # Brokerage per fill: min(max(0.005 * |q|, 1.00), 1 % of value) = 1.00 for the first
    # four fills; the last: min(max(0.005, 1.00), 0.40) = 0.40 (the cap wins). C = 4.40.
    no_splits = SplitFactors(())
    cost = metrics.commission_cost(hand_tables(), ibkr, no_splits)
    assert cost == Decimal("4.40")
    assert float(metrics.commission_bps(hand_tables(), ibkr, no_splits)) == pytest.approx(
        10.42407012556266
    )


def test_commission_cost_is_in_point_in_time_units(metrics: Any) -> None:
    # A 1-for-100 reverse split of AAA at FEB1 (ratio 0.01): the AAA fill of JAN4 is
    # 10 / 0.01 = 1000 actual shares at 1000.5 (v = 1000.5), brokerage
    # min(max(5.00, 1.00), 10.005) = 5.00 instead of 1.00; the AAA fill of FEB1 is after
    # the split. C = 4.40 + 4.00 = 8.40; with q * F (0.1 shares) it would stay 4.40.
    ibkr = IbkrFixed(IBKR_BASE_PARAMS)
    reverse_split = SplitFactors(((AAA, FEB1, 0.01),))
    assert metrics.commission_cost(hand_tables(), ibkr, reverse_split) == Decimal("8.40")


# --- the bootstrap ----------------------------------------------------------------------


def test_circular_block_indices_cover_every_month_equally(metrics: Any) -> None:
    # n = 4, block 3: two blocks per resample, cut to 4 months. A circular bootstrap has
    # uniform starts, so every month has frequency 1/4; a bootstrap that does not wrap
    # (starts 0 or 1) gives [0.25, 0.375, 0.25, 0.125].
    indices = metrics.circular_block_indices(np.random.default_rng(0), 4, 3, 40_000)
    assert indices.shape == (40_000, 4)
    frequency = np.bincount(indices.ravel(), minlength=4) / indices.size
    assert frequency == pytest.approx([0.25, 0.25, 0.25, 0.25], abs=0.01)
    # Starts 3 and 1: months 3, 0, 1 then 1, 2, 3, cut to the first four.
    wrapped = metrics.block_indices(np.array([[3, 1]]), 4, 3)
    assert wrapped.tolist() == [[3, 0, 1, 1]]


def test_breakeven_is_a_ratio_of_sums(metrics: Any) -> None:
    # G = 10 - 2 + 4 = 12 and N = 6000: 20 bps; the mean of the monthly ratios is 45 bps.
    g = [Decimal(10), Decimal(-2), Decimal(4)]
    n = [Decimal(1000), Decimal(4000), Decimal(1000)]
    result = metrics.bootstrap_breakeven(g, n, np.array([[0, 1, 2]]))
    assert result.tolist() == pytest.approx([20.0])


def test_the_lower_bound_is_the_fifth_percentile(metrics: Any) -> None:
    samples = np.arange(101.0)
    assert metrics.lower_bound(samples) == 5.0
    assert metrics.upper_percentile(samples) == 95.0


def test_a_constant_ratio_gives_a_degenerate_interval(metrics: Any) -> None:
    # G_m = 1..6 and N_m = 1000 G_m: every resample has 10 bps if G and N use the same
    # indices; independent draws would spread it.
    g = [Decimal(i) for i in range(1, 7)]
    n = [Decimal(1000 * i) for i in range(1, 7)]
    indices = metrics.circular_block_indices(np.random.default_rng(0), 6, 3, 200)
    samples = metrics.bootstrap_breakeven(g, n, indices)
    assert samples == pytest.approx(np.full(200, 10.0))


def test_k_counts_lower_bounds_strictly_above_c(metrics: Any) -> None:
    assert metrics.count_above([1.0, 2.0, 3.0], [2.0, 2.0, 2.0]) == 1
    with pytest.raises(ValueError, match="zip"):
        metrics.count_above([1.0, 2.0], [2.0])


# --- validity (hand case 2) -------------------------------------------------------------


def audit(fate: FateKind, lifecycle: Lifecycle = Lifecycle.OPEN) -> AuditRecordRow:
    return AuditRecordRow("s", "i", d(2012, 1, 4), lifecycle, 1.0, None, fate, None, None, None)


def test_a_vetoed_record_invalidates_a_run(metrics: Any) -> None:
    base = hand_tables()
    vetoed = dataclasses.replace(
        base, audit_records=(audit(FateKind.PASSED), audit(FateKind.VETOED))
    )
    rejected = dataclasses.replace(
        base,
        audit_records=(
            audit(FateKind.PASSED),
            audit(FateKind.REJECTED_UNSIZABLE),
            audit(FateKind.PASSED, Lifecycle.CLOSE),
        ),
    )
    assert metrics.vetoes(vetoed) == 1  # the positive control: the check sees a veto
    assert metrics.vetoes(rejected) == 0
    assert metrics.unsizable_opens(rejected) == (1, 2)


# --- the cost check through Run ---------------------------------------------------------

IBKR_BASE = commission(per_share="0.005", min_per_order="1.00", max_pct_of_trade_value="0.01")
IBKR_BASE_PARAMS = dict(IBKR_BASE.params)


def paths() -> tuple[Any, ...]:
    prices: dict[str, list[tuple[float, float]]] = {
        "AAA": [(50, 50), (50, 51), (52, 53), (53, 52), (51, 50), (50, 49), (48, 49)],
        "BBB": [(20, 20), (20, 20), (21, 21), (21, 20.5), (20, 19.5), (19, 19), (18, 18)],
        "CCC": [(30, 30), (30, 30), (31, 31), (31, 32), (32, 32), (32, 33), (33, 34)],
    }
    return tuple(
        bar(name, session, open_price, close_price)
        for name, series in prices.items()
        for session, (open_price, close_price) in zip(SESSIONS, series, strict=True)
    )


def run_pair(data_root: Path) -> tuple[Any, Any, Any, Any, Decimal, Decimal]:
    """The zero-cost run and the run with base commission and 3 bps, on one scenario.

    S1 decides: a long AAA, b short BBB. S3 decides: close a; x long AAA, y short AAA, so
    x and y trade one instrument in opposite directions in one decision and cross. S5
    decides: c long CCC, filled at the open of the last session. b, x, y and c are open at
    the end of the period.
    """
    schedule = (
        (S1, (open_("a", ("AAA", 1.0)), open_("b", ("BBB", -1.0)))),
        (S3, (close("a"), open_("x", ("AAA", 1.0)), open_("y", ("AAA", -1.0)))),
        (S5, (open_("c", ("CCC", 1.0)),)),
    )
    bars = paths()
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars)
    instruments = (AAA, BBB, CCC)
    common: dict[str, Any] = {
        "portfolio_construction": equal_size("10000"),
        "risk_manager": PASS_THROUGH,
        "borrow": borrow("0.003", "ACT/360"),
    }
    zero = make_config(snapshot_id, instruments, schedule, (), **common)
    costly = make_config(
        snapshot_id,
        instruments,
        schedule,
        (),
        commission=IBKR_BASE,
        slippage=slippage("3"),
        **common,
    )
    out = []
    for config in (zero, costly):
        completed = run(config, data_root=data_root)
        out.append(
            (
                read_run_result(completed.run_dir).tables,
                list(read_equity_curve(completed.run_dir)),
                completed.performance_metrics.total_net_pnl,
            )
        )
    (zero_tables, zero_equity, g), (cost_tables, _, cost_pnl) = out
    return zero_tables, zero_equity, cost_tables, g, cost_pnl, Decimal("3")


def test_zero_cost_and_cost_runs_through_run_satisfy_the_cost_identity(
    metrics: Any, data_root: Path
) -> None:
    zero, equity, cost, g, cost_pnl, slip = run_pair(data_root)
    # Preconditions: the scenario crosses internally and ends with open positions.
    assert any(a.kind is AllocationKind.CROSSED for a in zero.allocations)
    last = max(r.session for r in zero.ledger_cash)
    assert {p.instrument for p in zero.ledger_positions if p.session == last} >= {BBB, CCC}

    n = metrics.traded_notional(zero)
    series = metrics.monthly_series(zero, equity, Decimal("100000"))
    assert sum(series.n, Decimal(0)) == n
    assert sum(series.g, Decimal(0)) == g
    # N counts fills only: the notional of all allocations, crossed ones included, is larger.
    allocated = sum(
        (abs(a.quantity) * a.price for a in zero.allocations if a.price is not None), Decimal(0)
    )
    assert metrics.fill_notional(zero) < allocated

    check = metrics.cost_check(
        zero, cost, g, cost_pnl, IbkrFixed(IBKR_BASE_PARAMS), SplitFactors(()), slip
    )
    assert check.fills_equal
    assert check.n == n
    assert check.terminal_slippage > 0
    # The gap is slippage on the final positions plus the commission difference, up to the
    # rounding of fill prices and trade values.
    assert abs(check.residual) <= check.residual_bound
    assert check.residual_bound < Decimal("0.2")
    assert abs(check.gap) > 10 * check.residual_bound


# --- sectors and the PnL split (hand case 1) --------------------------------------------

SECTORS = {"AAA": "S1", "BBB": "S1", "CCC": "S2"}


def leg(intent_id: str, instrument: Instrument, weight: float | None) -> AuditLegRow:
    return AuditLegRow("s", intent_id, JAN4, instrument, weight, None, None, 0)


def trade(intent_id: str, pnl: str) -> TradeRow:
    zero = Decimal(0)
    return TradeRow(
        "s", intent_id, JAN4, FEB29, False, 20, zero, zero, zero, zero, Decimal(pnl), zero
    )


def test_the_sector_of_an_intent_comes_from_its_weighted_legs(metrics: Any) -> None:
    # i1 trades AAA and BBB (both S1); i2 trades CCC (S2). The unweighted leg of i1 on
    # DDD, an instrument that has no sector, must not be looked up.
    tables = dataclasses.replace(
        hand_tables(),
        audit_legs=(
            leg("i1", AAA, 1.0),
            leg("i1", BBB, -1.0),
            leg("i1", Instrument("DDD"), None),
            leg("i2", CCC, 1.0),
        ),
    )
    assert metrics.intent_sectors(tables, SECTORS) == {("s", "i1"): "S1", ("s", "i2"): "S2"}


def test_a_trade_that_spans_two_sectors_is_refused(metrics: Any) -> None:
    tables = dataclasses.replace(
        hand_tables(), audit_legs=(leg("i1", AAA, 1.0), leg("i1", CCC, -1.0))
    )
    with pytest.raises(ValueError):
        metrics.intent_sectors(tables, SECTORS)


def test_sector_pnl_sums_the_trade_pnl_by_the_sector_of_the_intent(metrics: Any) -> None:
    sectors = {("s", "i1"): "S1", ("s", "i2"): "S2"}
    trades = (trade("i1", "5.00"), trade("i2", "-2.00"), trade("i1", "1.50"))
    assert metrics.sector_pnl(trades, sectors) == {"S1": Decimal("6.50"), "S2": Decimal("-2.00")}


def test_sector_notional_counts_fills_and_final_positions_by_sector(metrics: Any) -> None:
    # S1: AAA 10 * 100 + 10 * 110 = 2100, BBB 20 * 50 + 20 * 52 = 2040; S2: CCC 40 and the
    # final position 41. The AAA position of 31 January is no final position. They add up
    # to N = 4221.
    notional = metrics.sector_notional(hand_tables(), SECTORS)
    assert notional == {"S1": Decimal("4140"), "S2": Decimal("81")}
    assert sum(notional.values()) == metrics.traded_notional(hand_tables())


def test_the_pnl_split_takes_borrow_and_dividends_out_of_g(metrics: Any) -> None:
    # Borrow 1.50 + 0.50 = 2.00 (the brokerage line is no borrow); dividends +5.00 on a long
    # and -1.00 on a short position = 4.00. G = trading - borrow + dividends, so with
    # G = 20 the trading PnL is 20 + 2 - 4 = 18.
    cost_lines = (
        CostLineRow(JAN31, AAA, CostKind.BORROW, None, Decimal("1.50")),
        CostLineRow(FEB29, CCC, CostKind.BORROW, None, Decimal("0.50")),
        CostLineRow(JAN4, AAA, CostKind.BROKERAGE, 1, Decimal("9.00")),
    )
    dividends = (
        DividendLineRow(JAN31, AAA, 10, Decimal("0.5"), Decimal("5.00")),
        DividendLineRow(FEB29, CCC, -1, Decimal("1.0"), Decimal("-1.00")),
    )
    tables = dataclasses.replace(hand_tables(), cost_lines=cost_lines, dividend_lines=dividends)
    split = metrics.pnl_split(tables, Decimal("20"))
    assert (split.trading, split.borrow, split.dividends) == (
        Decimal("18.00"),
        Decimal("2.00"),
        Decimal("4.00"),
    )


# --- the sweep's guards ------------------------------------------------------------------


def test_the_index_refuses_other_columns_and_a_missing_run(sweep: Any, tmp_path: Path) -> None:
    path = tmp_path / "index.csv"
    path.write_text("label,formation\nf126,126\n", encoding="utf-8")
    with pytest.raises(ValueError, match="columns"):
        sweep.read_index(path)
    base = sweep.load_base_config()
    rows = [
        sweep.IndexRow(i.label, i.point, i.role, run_config_id(i.config), "r" * 64)
        for i in sweep.run_items(base)
    ]
    sweep.check_index(rows, base)
    missing = rows[7].label
    with pytest.raises(ValueError, match=missing):
        sweep.check_index(rows[:7] + rows[8:], base)


class InlineExecutor:
    """A stand-in for the process pool: runs each task at once, in this process."""

    def __init__(self, max_workers: int, initializer: Any) -> None:
        pass

    def __enter__(self) -> InlineExecutor:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def submit(self, fn: Any, *args: Any) -> Future[Any]:
        future: Future[Any] = Future()
        future.set_result(fn(*args))
        return future

    def shutdown(self, wait: bool, cancel_futures: bool) -> None:
        return None


def fake_sweep(
    sweep: Any,
    monkeypatch: pytest.MonkeyPatch,
    *,
    odd: str | None = None,
    reproducible: bool = True,
) -> list[Any]:
    """`sweep.sweep` with an in-process pool and a `run_one` that reports a code identity
    "a" for every run, "b" for the run `odd`, and `reproducible` for every run."""

    def run_one(label: str, point: Any, cost: bool) -> Any:
        return sweep.Completed(
            label, f"id-{label}", "b" if label == odd else "a", reproducible, 1.0
        )

    monkeypatch.setattr(sweep, "ProcessPoolExecutor", InlineExecutor)
    monkeypatch.setattr(sweep, "run_one", run_one)
    return list(sweep.sweep(sweep.load_base_config(), 2))


def test_the_sweep_returns_one_index_row_per_run(
    sweep: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = fake_sweep(sweep, monkeypatch)
    assert [r.run_id for r in rows] == [f"id-{r.label}" for r in rows]
    assert len(rows) == 73


def test_the_sweep_stops_at_a_second_code_identity(
    sweep: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(RuntimeError, match="code identity"):
        fake_sweep(sweep, monkeypatch, odd="f252-wls-ewm-z2-p0.05-cost")


def test_the_sweep_stops_at_a_run_that_is_not_reproducible(
    sweep: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(RuntimeError, match="not reproducible"):
        fake_sweep(sweep, monkeypatch, reproducible=False)


def test_the_index_refuses_a_duplicated_run(sweep: Any) -> None:
    base = sweep.load_base_config()
    rows = [
        sweep.IndexRow(i.label, i.point, i.role, run_config_id(i.config), "r" * 64)
        for i in sweep.run_items(base)
    ]
    with pytest.raises(ValueError, match="73 runs"):
        sweep.check_index([*rows, rows[0]], base)


# --- the cost check: fills and the commission difference --------------------------------


def test_the_cost_check_sees_a_changed_or_missing_fill(metrics: Any) -> None:
    zero = hand_tables()
    assert metrics.fills_match(zero, hand_tables())
    changed = dataclasses.replace(FILLS[0], quantity=11)
    assert not metrics.fills_match(zero, hand_tables((changed, *FILLS[1:])))
    assert not metrics.fills_match(zero, hand_tables(FILLS[:-1]))


def test_the_commission_difference_is_the_zero_cost_commission_minus_the_booked_one(
    metrics: Any,
) -> None:
    ibkr = IbkrFixed(IBKR_BASE_PARAMS)
    # C = 4.40 (hand case 1), N = 4221, N_terminal = 41, G = 60, c_slip = 3 bps.
    # G - c * N = 60 - 4.40 - 0.0003 * 4221 = 54.3337. The run with costs booked 4.30, so the
    # commission difference is +0.10; the terminal slippage is 0.0003 * 41 = 0.0123. With a
    # net PnL of 54.447 the gap is 0.1133 and the residual 0.001; a wrong sign of the
    # difference would leave 0.201.
    booked = (CostLineRow(JAN4, AAA, CostKind.BROKERAGE, 1, Decimal("4.30")),)
    cost = dataclasses.replace(hand_tables(), cost_lines=booked)
    check = metrics.cost_check(
        hand_tables(), cost, Decimal("60"), Decimal("54.447"), ibkr, SplitFactors(()), Decimal("3")
    )
    assert check.fills_equal
    assert check.commission_difference == Decimal("0.10")
    assert check.terminal_slippage == Decimal("0.0123")
    assert check.residual == Decimal("0.001000000000000000000000")
    assert abs(check.residual) <= check.residual_bound
