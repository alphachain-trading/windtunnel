"""The hedge estimation research: its runs and its metrics (research/02-hedge-estimation/).

The research directories are no packages: their modules are imported with the directory on
`sys.path` (the sweep puts research 01's directory there itself). The synthetic runs come
from the design of the pair selection tests; the notebook needs the real snapshot and the
stored runs of the sweep, so no test executes it.
"""

from __future__ import annotations

import dataclasses
import importlib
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

from tests.test_pair_selection import (
    CLOSES,
    ELIGIBLE,
    FACTOR,
    SESSIONS,
    Traced,
    params,
    selection,
    traced_run,
)
from windtunnel.engine import data_view, load_market_data
from windtunnel.engine.mark_price import mark_prices
from windtunnel.kernel import FateKind, Instrument, Lifecycle, Session
from windtunnel.run import resolve_data_root, run_config_id
from windtunnel.snapshot import read_snapshot

RESEARCH = Path(__file__).resolve().parents[1] / "research" / "02-hedge-estimation"
BREAKEVEN = Path(__file__).resolve().parents[1] / "research" / "01-breakeven-cost"


@pytest.fixture
def sweep(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(RESEARCH))
    return importlib.import_module("hedge_sweep")


@pytest.fixture
def metrics(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(RESEARCH))
    return importlib.import_module("hedge_metrics")


def thaw(value: Any) -> Any:
    if isinstance(value, tuple):
        return [thaw(v) for v in value]
    if hasattr(value, "items"):
        return {k: thaw(v) for k, v in value.items()}
    return value


# --- the runs ----------------------------------------------------------------------------


def test_the_sweep_has_144_distinct_runs_of_36_configs_in_four_arms(sweep: Any) -> None:
    base = sweep.bs.load_base_config()
    points = sweep.points()
    assert len(points) == 144
    assert len({run_config_id(sweep.build_config(base, p)) for p in points}) == 144
    arms = Counter(p.config_label for p in points)
    assert len(arms) == 36 and set(arms.values()) == {4}
    assert {(p.arm.kind, p.arm.fit_on) for p in points} == set(
        product(("ols", "pca"), ("levels", "returns"))
    )
    assert {(p.formation, p.factor_kind, p.z_kind, p.entry_z) for p in points} == set(
        product((126, 252, 504), ("wls", "ols"), ("ewm", "rolling"), ("1", "1.5", "2"))
    )
    assert sweep.ARMS[0] == sweep.Arm(*sweep.BASELINE)


def test_the_hedge_window_follows_d3(sweep: Any) -> None:
    # Levels: lookback = formation, min_observations = formation * 125 // 126, as research
    # 01; returns: both one less.
    expected = {
        ("levels", 126): (126, 125),
        ("levels", 252): (252, 250),
        ("levels", 504): (504, 500),
        ("returns", 126): (125, 124),
        ("returns", 252): (251, 249),
        ("returns", 504): (503, 499),
    }
    base = sweep.bs.load_base_config()
    for p in sweep.points():
        (entry,) = sweep.build_config(base, p).strategies
        hedge = thaw(entry.params)["hedge"]
        assert hedge == {
            "kind": p.arm.kind,
            "fit_on": p.arm.fit_on,
            "lookback": expected[(p.arm.fit_on, p.formation)][0],
            "min_observations": expected[(p.arm.fit_on, p.formation)][1],
        }
        # The hedge window spans `formation` sessions in every arm, and the Engle-Granger
        # test needs the same valid levels.
        extra = 1 if p.arm.fit_on == "returns" else 0
        assert hedge["lookback"] + extra == p.formation
        assert hedge["min_observations"] + extra == p.formation * 125 // 126


def test_a_run_differs_from_research_01_only_in_hedge_and_notional(sweep: Any) -> None:
    base = sweep.bs.load_base_config()
    for p in sweep.points():
        config = sweep.build_config(base, p)
        reference = sweep.bs.build_config(base, p.grid_point, cost=False)
        assert p.grid_point.max_p_value == "1.0"
        (entry,), (ref_entry,) = config.strategies, reference.strategies
        params_, ref_params = thaw(entry.params), thaw(ref_entry.params)
        assert {k: v for k, v in params_.items() if k != "hedge"} == {
            k: v for k, v in ref_params.items() if k != "hedge"
        }
        assert entry.refit_schedule == ref_entry.refit_schedule
        assert dict(config.portfolio_construction.params) == {"gross_notional": "100000"}
        assert dict(config.risk_manager.params) == {
            "max_gross_exposure": "100000000",
            "max_intent_gross_notional": "100000",
        }
        assert set(config.commission.params.values()) == {"0"}
        assert dict(config.slippage.params) == {"bps": "0"}
        same = dataclasses.replace(
            config,
            strategies=reference.strategies,
            portfolio_construction=reference.portfolio_construction,
            risk_manager=reference.risk_manager,
        )
        assert same == reference
        if (p.arm.kind, p.arm.fit_on) == sweep.BASELINE:
            assert ref_params["hedge"]["kind"] == "ols"
            assert ref_params["hedge"]["fit_on"] == "levels"
            assert params_["hedge"] == ref_params["hedge"]


def index_rows(sweep: Any) -> list[Any]:
    base = sweep.bs.load_base_config()
    return [
        sweep.IndexRow(p, run_config_id(sweep.build_config(base, p)), f"r{k:063d}")
        for k, p in enumerate(sweep.points())
    ]


def test_the_index_round_trips_and_refuses_a_wrong_missing_or_repeated_run(
    sweep: Any, tmp_path: Path
) -> None:
    base = sweep.bs.load_base_config()
    rows = index_rows(sweep)
    path = tmp_path / "index.csv"
    sweep.write_index(path, rows)
    assert sweep.read_index(path) == rows
    sweep.check_index(rows, base)
    wrong = [dataclasses.replace(rows[5], run_config_id="0" * 64), *rows[:5], *rows[6:]]
    with pytest.raises(ValueError, match=rows[5].point.label):
        sweep.check_index(wrong, base)
    with pytest.raises(ValueError, match=rows[7].point.label):
        sweep.check_index(rows[:7] + rows[8:], base)
    with pytest.raises(ValueError, match="repeated"):
        sweep.check_index([*rows[1:], rows[1]], base)
    path.write_text("label,formation\nf126,126\n", encoding="utf-8")
    with pytest.raises(ValueError, match="columns"):
        sweep.read_index(path)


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
    progress: Path | None = None,
    stored: frozenset[str] = frozenset(),
) -> tuple[list[Any], list[str]]:
    """`sweep.sweep` with an in-process pool and a `run_one` that reports code identity
    "a" ("b" for the run `odd`); runs with an ID in `stored` count as stored with traces.
    Returns the index rows and the labels that were run."""
    ran: list[str] = []

    def run_one(point: Any) -> Any:
        ran.append(point.label)
        identity = "b" if point.label == odd else "a"
        return sweep.Completed(point.label, f"id-{point.label}", identity, reproducible, 1.0)

    def stored_with_traces(run_id: str, strategy_id: str) -> Any:
        if run_id in stored:
            return sweep.Completed("", run_id, "a", True, 0.0)
        return None

    monkeypatch.setattr(sweep, "ProcessPoolExecutor", InlineExecutor)
    monkeypatch.setattr(sweep, "run_one", run_one)
    monkeypatch.setattr(sweep, "stored_with_traces", stored_with_traces)
    rows = sweep.sweep(sweep.bs.load_base_config(), 2, progress=progress)
    return rows, ran


def test_the_sweep_returns_one_index_row_per_run_in_grid_order(
    sweep: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows, ran = fake_sweep(sweep, monkeypatch)
    assert [r.point for r in rows] == sweep.points()
    assert [r.run_id for r in rows] == [f"id-{r.point.label}" for r in rows]
    assert len(ran) == 144


def test_the_sweep_stops_at_a_second_code_identity_or_a_run_that_is_not_reproducible(
    sweep: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(RuntimeError, match="code identity"):
        fake_sweep(sweep, monkeypatch, odd="f252-wls-ewm-z2-pca-returns")
    with pytest.raises(RuntimeError, match="not reproducible"):
        fake_sweep(sweep, monkeypatch, reproducible=False)


def test_a_restarted_sweep_takes_the_stored_runs_of_its_progress_file(
    sweep: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    progress = tmp_path / "progress.csv"
    first, ran = fake_sweep(sweep, monkeypatch, progress=progress)
    assert len(ran) == 144 and len(sweep.read_index(progress)) == 144
    # Ten runs are stored with their traces; the restarted sweep runs only the others.
    stored = frozenset(r.run_id for r in first[:10])
    again, ran = fake_sweep(sweep, monkeypatch, progress=progress, stored=stored)
    assert len(ran) == 134
    assert not set(ran) & {r.point.label for r in first[:10]}
    assert [r.run_id for r in again] == [r.run_id for r in first]


# --- D3 through the real entry point: the same tests in all four arms ---------------------
#
# The design of the pair selection tests: three eligible instruments and one factor, a
# factor lookback of 60 sessions (the formation here), weekly refits. ZZ has no bar on rows
# 120 and 121, so the pairs with ZZ have a multi-session residual return. Every pair with a
# test is selected (max_p_value 1, max_pairs 3), as in the research. The hedge window comes
# from `hedge_window(60, fit_on)`.

FORMATION = 60


def arm_run(sweep: Any, root: Path, kind: str, fit_on: str, lookback: int | None = None) -> Traced:
    closes = {name: series.copy() for name, series in CLOSES.items()}
    closes["ZZ"][120:122] = np.nan
    window, min_observations = sweep.hedge_window(FORMATION, fit_on)
    hedge = {
        "kind": kind,
        "fit_on": fit_on,
        "lookback": window if lookback is None else lookback,
        "min_observations": min_observations,
    }
    strategy_params = params(hedge=hedge, pair_selection=selection(max_p_value="1.0", max_pairs=3))
    return traced_run(root, closes, strategy_params)


@dataclasses.dataclass(frozen=True)
class ArmRun:
    traced: Traced
    root: Path


@pytest.fixture(scope="module")
def arm_runs(tmp_path_factory: pytest.TempPathFactory) -> dict[tuple[str, str], ArmRun]:
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(RESEARCH))
        sweep = importlib.import_module("hedge_sweep")
        runs = {}
        for kind, fit_on in product(("ols", "pca"), ("levels", "returns")):
            root = tmp_path_factory.mktemp(f"{kind}-{fit_on}") / "data"
            runs[kind, fit_on] = ArmRun(arm_run(sweep, root, kind, fit_on), root)
        return runs


def test_all_four_arms_run_the_same_engle_granger_tests(
    metrics: Any, arm_runs: dict[tuple[str, str], ArmRun]
) -> None:
    tests = {
        arm: metrics.engle_granger_tests(found.traced.trace["cointegration"])
        for arm, found in arm_runs.items()
    }
    baseline = tests["ols", "levels"]
    assert sum(1 for values in baseline.values() if values[2] is not None) >= 40
    for arm, found in tests.items():
        assert metrics.differing_tests(baseline, found) == [], arm


def test_a_returns_arm_with_the_levels_lookback_would_run_other_tests(
    sweep: Any, metrics: Any, arm_runs: dict[tuple[str, str], ArmRun], tmp_path: Path
) -> None:
    # The negative control of D3: under "returns" with lookback = formation the window is
    # one session longer, so the tests differ.
    traced = arm_run(sweep, tmp_path / "data", "ols", "returns", lookback=FORMATION)
    baseline = metrics.engle_granger_tests(arm_runs["ols", "levels"].traced.trace["cointegration"])
    other = metrics.engle_granger_tests(traced.trace["cointegration"])
    assert metrics.differing_tests(baseline, other) != []


def test_a_selected_pair_without_a_hedge_fit_is_counted_not_compared(metrics: Any) -> None:
    rows: list[dict[str, Any]] = [
        {"fit_id": "p-1", "first_leg": "A", "second_leg": "B", "observations": 60,
         "statistic": -3.0, "p_value": 0.04, "selected": True},
        {"fit_id": "p-1", "first_leg": "A", "second_leg": "C", "observations": 60,
         "statistic": -2.0, "p_value": 0.4, "selected": False},
        {"fit_id": "p-1", "first_leg": "B", "second_leg": "C", "observations": None,
         "statistic": None, "p_value": None, "selected": False},
        {"fit_id": None, "first_leg": "A", "second_leg": "B", "observations": None,
         "statistic": None, "p_value": None, "selected": False},
    ]  # fmt: skip
    assert metrics.selected_without_hedge_fit(rows) == 1
    flipped = [dict(rows[0], selected=False), *rows[1:]]
    tests, other = metrics.engle_granger_tests(rows), metrics.engle_granger_tests(flipped)
    assert metrics.differing_tests(tests, other) == []
    assert len(tests) == 3


# --- D9: rho and the reproduction of the recorded hedge ratio -----------------------------


def rebuilt(metrics: Any, root: Path) -> Any:
    """The `ResidualWindows` of a design run, from its stored snapshot. The hedge window
    spans `FORMATION` sessions in every arm."""
    resolved = resolve_data_root(root)
    (snapshot_dir,) = resolved.snapshot_store.iterdir()
    snapshot = read_snapshot(resolved.snapshot_store, snapshot_dir.name)
    instruments = tuple(Instrument(i) for i in sorted((*ELIGIBLE, FACTOR)))
    market = load_market_data(snapshot, instruments, SESSIONS[0], SESSIONS[199])
    view = data_view(market, market.sessions[-1])
    return metrics.ResidualWindows(
        view.sessions,
        instruments,
        metrics.masked_index(view, instruments, {}, {}),
        metrics.factors_by_instrument(params()),
        FORMATION,
        FORMATION,
    )


def test_the_rebuilt_levels_reproduce_every_recorded_hedge_ratio(
    sweep: Any, metrics: Any, arm_runs: dict[tuple[str, str], ArmRun]
) -> None:
    eligible = tuple(Instrument(i) for i in ELIGIBLE)
    for (kind, fit_on), found in arm_runs.items():
        tables = found.traced.tables
        windows = rebuilt(metrics, found.root)
        _, min_observations = sweep.hedge_window(FORMATION, fit_on)
        opens = metrics.opened_intents(tables)
        weights = metrics.leg_weights(tables.audit_legs, opens, eligible)
        assert len(opens) >= 5
        for record in opens:
            reference = metrics.parse_reference(record.strategy_reference)
            legs = weights[record.intent_id]
            levels = windows.levels(legs.first, legs.second, reference)
            beta = metrics.reproduced_hedge_ratio(levels, kind, fit_on, min_observations)
            assert beta is not None
            assert metrics.relative_error(beta, reference.hedge_ratio) < 1e-9
            # The leg weights carry the hedge ratio: w2 = -beta * w1.
            assert legs.w_second == pytest.approx(-reference.hedge_ratio * legs.w_first)
            # At most formation - 1 residual returns in the hedge window, in every arm.
            assert len(levels.hedge_returns()) <= FORMATION - 1
            assert -1 <= metrics.residual_correlation(levels) <= 1


def test_rho_is_the_correlation_of_the_hedge_window_returns(metrics: Any) -> None:
    # Two legs with zero constants and loadings: the residual returns are the log returns.
    # The hedge window is the last 4 of 6 sessions, so its 3 returns are rows 3..5.
    sessions = [Session(date(2026, 1, d)) for d in range(5, 11)]
    a, b, f = Instrument("A"), Instrument("B"), Instrument("F")
    first = np.array([0.0, 0.5, -0.5, 0.01, 0.02, -0.03])
    second = np.array([0.0, 0.1, 0.2, 0.02, 0.04, -0.06])  # 2 x first in the window
    index = np.column_stack([np.exp(np.cumsum(first)), np.exp(np.cumsum(second)), np.ones(6)])
    windows = metrics.ResidualWindows(sessions, [a, b, f], index, {a: [f], b: [f]}, 5, 4)
    reference = metrics.OpenReference(
        sessions[-1], 0.5, {a: 0.0, b: 0.0}, {a: {f: 0.0}, b: {f: 0.0}}
    )
    levels = windows.levels(a, b, reference)
    np.testing.assert_allclose(levels.hedge_returns(), np.column_stack([first, second])[3:])
    assert metrics.residual_correlation(levels) == pytest.approx(1.0)
    negative = metrics.ResidualWindows(
        sessions, [a, b, f], index[:, [0, 0, 2]] ** np.array([1, -1, 1]), {a: [f], b: [f]}, 5, 4
    )
    assert metrics.residual_correlation(negative.levels(a, b, reference)) == pytest.approx(-1.0)


def test_the_hedge_ratio_groups_follow_the_leg_weights(metrics: Any) -> None:
    a, b = Instrument("A"), Instrument("B")
    hedged = metrics.LegWeights(a, b, 0.5, -0.5)
    same_side = metrics.LegWeights(a, b, 0.9, 0.1)
    assert not hedged.negative_hedge_ratio and hedged.small_leg_share == 0.5
    assert same_side.negative_hedge_ratio and same_side.small_leg_share == pytest.approx(0.1)
    assert same_side.near_single_stock and not hedged.near_single_stock
    # Exactly 20 % is not below 20 %.
    assert not metrics.LegWeights(a, b, 0.8, -0.2).near_single_stock


def test_the_rho_buckets_are_closed_at_their_lower_edge(metrics: Any) -> None:
    assert [metrics.bucket_of(x) for x in (-0.01, 0.0, 0.19, 0.2, 0.4, 0.9)] == [
        "below 0",
        "0 to 0.2",
        "0 to 0.2",
        "0.2 to 0.4",
        "above 0.4",
        "above 0.4",
    ]


def test_an_open_is_an_intent_only_if_it_passed(metrics: Any, arm_runs: Any) -> None:
    tables = arm_runs["ols", "levels"].traced.tables
    opens = metrics.opened_intents(tables)
    assert opens
    assert all(r.lifecycle is Lifecycle.OPEN for r in opens)
    assert all(r.fate in (FateKind.PASSED, FateKind.SCALED) for r in opens)


# --- the notebook's metrics on synthetic data with a known answer --------------------------


def test_the_bonferroni_percentiles_are_exact(metrics: Any) -> None:
    lower, upper = metrics.LOWER_QUANTILE, metrics.UPPER_QUANTILE
    assert lower == pytest.approx(0.05 / 6)
    assert upper == pytest.approx(1 - 0.05 / 6)


def test_net_monthly_pnl_subtracts_c_times_the_monthly_notional(metrics: Any) -> None:
    g = [Decimal(100), Decimal(-50)]
    n = [Decimal(1_000_000), Decimal(0)]
    # c = 5 bps: 100 - 0.0005 x 1,000,000 = -400; no notional, no cost.
    np.testing.assert_allclose(metrics.net_monthly(g, n, Decimal(5)), [-400.0, -50.0])


def test_the_sharpe_ratio_is_annualised_with_the_sample_deviation(metrics: Any) -> None:
    # mean 2.5, sample standard deviation sqrt(5 / 3), times sqrt(12).
    expected = 2.5 / np.sqrt(5 / 3) * np.sqrt(12)
    assert float(metrics.sharpe(np.array([1.0, 2.0, 3.0, 4.0]))) == pytest.approx(expected)
    resamples = np.array([[1.0, 2.0, 3.0, 4.0], [4.0, 4.0, 2.0, 2.0]])
    np.testing.assert_allclose(
        metrics.sharpe(resamples), [expected, 3.0 / np.sqrt(4 / 3) * np.sqrt(12)]
    )


def test_a_contrast_of_identical_arms_is_zero_on_every_resample(metrics: Any) -> None:
    rng = np.random.default_rng(3)
    baseline = [rng.normal(size=24) for _ in range(5)]
    indices = rng.integers(0, 24, size=(200, 24))
    item = metrics.contrast(baseline, baseline, metrics.sharpe, indices)
    assert item.estimate == 0 and item.lower == 0 and item.upper == 0
    assert item.per_config == (0.0,) * 5
    assert metrics.reading(item) == "no difference detected"


def test_a_contrast_resamples_the_same_months_for_arm_and_baseline(metrics: Any) -> None:
    # With the mean as the statistic, an arm that is the baseline plus 1 in every month
    # differs by exactly 1 on every resample only if both arms draw the same months.
    rng = np.random.default_rng(4)
    baseline = [rng.normal(size=30) for _ in range(4)]
    arm = [b + 1.0 for b in baseline]
    indices = rng.integers(0, 30, size=(500, 30))
    item = metrics.contrast(arm, baseline, lambda x: x.mean(axis=-1), indices)
    assert item.estimate == pytest.approx(1.0)
    np.testing.assert_allclose(item.samples, 1.0)
    assert item.lower == pytest.approx(1.0) and item.upper == pytest.approx(1.0)
    assert metrics.reading(item) == "better than the baseline"


def test_a_contrast_takes_the_bonferroni_percentiles_of_the_mean_over_configs(
    metrics: Any,
) -> None:
    # One month per config and resample: resample k picks month k, so the mean over the two
    # configs of (arm - baseline) on resample k is k; the samples are 0..1199.
    resamples = 1200
    arm = [np.arange(resamples, dtype=float), np.arange(resamples, dtype=float) + 2]
    baseline = [np.zeros(resamples), np.full(resamples, 2.0)]
    indices = np.arange(resamples)[:, None]
    item = metrics.contrast(arm, baseline, lambda x: x.mean(axis=-1), indices)
    np.testing.assert_allclose(item.samples, np.arange(resamples))
    assert item.lower == pytest.approx(np.quantile(np.arange(resamples), 0.05 / 6))
    assert item.upper == pytest.approx(np.quantile(np.arange(resamples), 1 - 0.05 / 6))
    assert item.lower == pytest.approx(0.008333 * 1199, rel=1e-3)
    worse = metrics.contrast(baseline, [a + 5 for a in baseline], lambda x: x.mean(axis=-1),
                             np.zeros((10, 1), dtype=np.int64))  # fmt: skip
    assert metrics.reading(worse) == "worse than the baseline"


def test_the_breakeven_statistic_is_a_ratio_of_sums(metrics: Any) -> None:
    series = np.array([[1.0, 2.0], [100.0, 100.0]])
    assert float(metrics.breakeven_statistic(series)) == pytest.approx(150.0)
    # On resamples (2, resamples, months): month 1 twice gives 4 / 200, month 0 twice 2 / 200.
    np.testing.assert_allclose(
        metrics.breakeven_statistic(series[..., np.array([[1, 1], [0, 0]])]), [200.0, 100.0]
    )


def test_group_totals_sum_pnl_and_notional_per_group(metrics: Any) -> None:
    group_of = {"a": "x", "b": "x", "c": "y"}
    pnl = {"a": Decimal(10), "b": Decimal(-4), "c": Decimal(3)}
    notional = {"a": Decimal(10_000), "b": Decimal(20_000), "c": Decimal(0)}
    totals = metrics.group_totals(group_of, pnl, notional)
    assert totals["x"] == metrics.GroupTotals(2, Decimal(6), Decimal(30_000))
    assert totals["x"].pnl_per_notional_bps == pytest.approx(2.0)
    assert np.isnan(totals["y"].pnl_per_notional_bps)


def test_the_market_part_of_the_intents_notionals_is_the_fills_part_of_n(
    metrics: Any, arm_runs: dict[tuple[str, str], ArmRun], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(BREAKEVEN))
    bm = importlib.import_module("breakeven_metrics")
    for arm, found in arm_runs.items():
        tables = found.traced.tables
        resolved = resolve_data_root(found.root)
        (snapshot_dir,) = resolved.snapshot_store.iterdir()
        snapshot = read_snapshot(resolved.snapshot_store, snapshot_dir.name)
        instruments = tuple(Instrument(i) for i in sorted((*ELIGIBLE, FACTOR)))
        market = load_market_data(snapshot, instruments, SESSIONS[0], SESSIONS[199])
        marks = {i: m.price for i, m in mark_prices(data_view(market, market.sessions[-1])).items()}
        notional, market_part = metrics.intent_notional(tables, marks)
        assert market_part == bm.fill_notional(tables), arm
        assert market_part > 0
        # Crosses and the open positions come on top of the market part.
        assert sum(notional.values()) >= market_part
        opened = {r.intent_id for r in metrics.opened_intents(tables)}
        assert set(notional) <= opened
