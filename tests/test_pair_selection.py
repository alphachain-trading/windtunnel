"""Pair selection by an Engle-Granger test at each refit, through Run (#318; ADR 0007).

The design (`tests.pair_selection_support`) has three eligible instruments in an unsorted
order (ZZ, AA, MM) and one factor (MKT), so the candidate pairs are (ZZ, AA), (ZZ, MM) and
(AA, MM) and a strategy that sorts `eligible` tests other pairs with other first legs. The
expected values come from the independent numpy model of that module, not from windtunnel
or statsmodels.

A RuntimeWarning is an error in this module.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import numpy as np
import pytest
from numpy.typing import NDArray

from tests.cost_configs import ZERO_BORROW, ZERO_COMMISSION, ZERO_SLIPPAGE
from tests.pair_selection_support import (
    ModelParams,
    ModelRefit,
    bars_of,
    design_bars,
    frozen_z_score,
    levels_at,
    model_refit,
    selected_pairs,
)
from tests.synthetic_factor_pair import synthetic_factor_pair_bars
from tests.synthetic_pair import weekdays
from tests.synthetic_snapshots import build_snapshot
from tests.test_pairs_trading import open_record, open_weights
from windtunnel.components.strategy import ResidualPairsTrading
from windtunnel.components.strategy.features import CointegrationTest, LevelFit
from windtunnel.components.strategy.pair_selection import select
from windtunnel.kernel import (
    AllocationKind,
    AllocationOutcome,
    ComponentConfig,
    FillConvention,
    InitialCapital,
    Instrument,
    PriceField,
    RefitSchedule,
    ResultTables,
    RunConfig,
    RunConfigError,
    Session,
    StrategyEntry,
)
from windtunnel.persistence import read_run_result
from windtunnel.persistence.trace_store import read_trace
from windtunnel.run import RunError, run
from windtunnel.run.normalization import normalize_run_config
from windtunnel.snapshot import Bar, Dividend

pytestmark = pytest.mark.filterwarnings("error::RuntimeWarning")

COMPONENT: Final = "windtunnel.components.strategy:ResidualPairsTrading"
ELIGIBLE: Final = ("ZZ", "AA", "MM")
FACTOR: Final = "MKT"
PAIRS: Final = (("ZZ", "AA"), ("ZZ", "MM"), ("AA", "MM"))
SESSIONS: Final = weekdays(date(2026, 1, 5), 200)
PERIOD_START: Final = 80
REL: Final = 1e-7
TRACE: Final = frozenset({"cointegration", "fit", "levels", "factor_fit", "signal"})

MODEL: Final = ModelParams(
    eligible=ELIGIBLE,
    factors=(FACTOR,),
    factor_lookback=60,
    factor_min_observations=40,
    half_life=30,
    hedge_lookback=61,
    hedge_min_observations=40,
    lags=1,
)


def selection(**changes: Any) -> dict[str, Any]:
    return {
        "kind": "engle_granger",
        "eligible": list(ELIGIBLE),
        "lags": 1,
        "max_p_value": "0.05",
        "max_pairs": 1,
    } | changes


def params(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "pair_selection": selection(),
        "factor_model": {
            "kind": "wls",
            "factors": [FACTOR],
            "return_type": "log",
            "lookback": 60,
            "min_observations": 40,
            "half_life": 30,
        },
        "eligibility_windows": {"first_sessions": {}, "last_sessions": {}},
        "hedge": {"kind": "ols", "lookback": 61, "min_observations": 40},
        "z_score": {"kind": "frozen"},
        "entry_conditions": [{"kind": "z_threshold", "entry_z": "1"}],
        "exit_z": "0",
        "exits": [{"kind": "time_stop", "sessions": 8, "cooldown": "none"}],
    }
    return base | changes


def config(
    snapshot_id: str,
    strategy_params: Mapping[str, Any],
    end: int = 199,
    instruments: tuple[str, ...] = (*ELIGIBLE, FACTOR),
) -> RunConfig:
    return RunConfig(
        config_schema_version=1,
        snapshot_id=snapshot_id,
        instruments=tuple(Instrument(i) for i in sorted(instruments)),
        history_start=SESSIONS[0],
        period_start=SESSIONS[PERIOD_START],
        period_end=SESSIONS[end],
        fill_convention=FillConvention(1, PriceField.OPEN),
        backend="native",
        initial_capital=InitialCapital(Decimal("100000.00"), "USD"),
        strategies=(
            StrategyEntry(
                id="selection",
                component=COMPONENT,
                refit_schedule=RefitSchedule.LAST_SESSION_OF_ISO_WEEK,
                params=strategy_params,
            ),
        ),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction:EqualSize",
            {"gross_notional": "10000"},
        ),
        risk_manager=ComponentConfig("windtunnel.components.risk_manager:PassThrough", {}),
        commission=ZERO_COMMISSION,
        borrow=ZERO_BORROW,
        slippage=ZERO_SLIPPAGE,
    )


@dataclass(frozen=True, slots=True)
class Traced:
    tables: ResultTables
    trace: dict[str, tuple[dict[str, Any], ...]]


def traced_run(
    data_root: Path,
    closes: Mapping[str, NDArray[np.float64]],
    strategy_params: Mapping[str, Any],
    end: int = 199,
    kinds: frozenset[str] = TRACE,
    dividends: Sequence[Dividend] = (),
    instruments: tuple[str, ...] = (*ELIGIBLE, FACTOR),
) -> Traced:
    snapshot_id = build_snapshot(
        data_root / "snapshots", SESSIONS, bars_of(SESSIONS, closes), dividends
    )
    run_dir = run(
        config(snapshot_id, strategy_params, end, instruments), data_root=data_root, trace=kinds
    ).run_dir
    return Traced(
        read_run_result(run_dir).tables,
        {k: read_trace(run_dir, "selection", k).rows for k in kinds},
    )


def refit_rows(traced: Traced) -> dict[Session, list[dict[str, Any]]]:
    """The `cointegration` records by refit call, in candidate-pair order."""
    by_session: dict[Session, list[dict[str, Any]]] = {}
    for row in traced.trace["cointegration"]:
        by_session.setdefault(row["session"], []).append(row)
    return by_session


def signals(traced: Traced) -> dict[tuple[Session, tuple[str, str]], dict[str, Any]]:
    """The `signal` records by decision session and candidate pair."""
    by_key: dict[tuple[Session, tuple[str, str]], dict[str, Any]] = {}
    for row in traced.trace["signal"]:
        key = (row["session"], (row["first_leg"], row["second_leg"]))
        assert key not in by_key
        by_key[key] = row
    return by_key


def model_of(closes: Mapping[str, NDArray[np.float64]], session: Session) -> ModelRefit | None:
    return model_refit(closes, SESSIONS.index(session), MODEL)


def adopted(model: ModelRefit | None) -> bool:
    """Whether the model's refit is adopted: a valid factor model and a valid level fit of at
    least one candidate pair."""
    return model is not None and any(t is not None for t in model.tests)


def approx(value: float) -> Any:
    return pytest.approx(value, rel=REL, abs=1e-10)


def assert_run_follows_the_model(
    traced: Traced,
    closes: Mapping[str, NDArray[np.float64]],
    model_params: ModelParams,
    max_p_value: float,
    max_pairs: int = 1,
) -> dict[str, int]:
    """Every refit call's `cointegration`, `fit` and `factor_fit` records and every decision's
    `signal` and `levels` records equal the independent model's, including the fitted state
    each rule rests on. Returns the counts of what the run held: adopted refits, empty
    selections, refits not adopted, and decisions with a z-score."""
    by_session = refit_rows(traced)
    fits: dict[Session, list[dict[str, Any]]] = {}
    for fit_row in traced.trace["fit"]:
        fits.setdefault(fit_row["session"], []).append(fit_row)
    factor_fits: dict[Any, list[dict[str, Any]]] = {}
    for row in traced.trace["factor_fit"]:
        factor_fits.setdefault(row["session"], []).append(row)
    models = {s: model_refit(closes, SESSIONS.index(s), model_params) for s in by_session}
    counts = {"adopted": 0, "empty": 0, "not_adopted": 0, "z_scores": 0}
    # The refits in order: (session, model, selected pairs) of the adopted ones.
    states: list[tuple[Session, ModelRefit, tuple[int, ...]]] = []
    for session, rows in by_session.items():
        model = models[session]
        assert [(r["first_leg"], r["second_leg"]) for r in rows] == list(PAIRS)
        fit_rows = fits[session]
        assert [(r["first_leg"], r["second_leg"]) for r in fit_rows] == list(PAIRS)
        records = factor_fits[session]
        assert [(r["instrument"], r["factor"]) for r in records] == [(e, FACTOR) for e in ELIGIBLE]
        if model is None or not adopted(model):
            counts["not_adopted"] += 1
            assert all(r["fit_id"] is None and r["selected"] is False for r in rows)
            assert all(
                r[k] is None
                for r in rows
                for k in ("hedge_ratio", "observations", "statistic", "p_value")
            )
            assert all(fit["valid"] is False for fit in fit_rows)
            assert all(
                fit[k] is None
                for fit in fit_rows
                for k in ("hedge_ratio", "mean", "standard_deviation")
            )
            assert all(r["constant"] is None and r["loading"] is None for r in records)
            continue
        selected = selected_pairs(model.tests, max_p_value, max_pairs)
        states.append((session, model, selected))
        counts["adopted"] += 1
        counts["empty"] += not selected
        assert {r["fit_id"] for r in rows} == {f"pair_selection-{session.isoformat()}"}
        assert [r["selected"] for r in rows] == [k in selected for k in range(3)]
        for row, test in zip(rows, model.tests, strict=True):
            if test is None:
                assert all(
                    row[k] is None for k in ("hedge_ratio", "observations", "statistic", "p_value")
                )
                continue
            assert row["observations"] == test.observations
            assert row["hedge_ratio"] == approx(test.hedge_ratio)
            assert row["statistic"] == approx(test.statistic)
            assert row["p_value"] == approx(test.p_value)
        # An adopted refit: `valid` on every pair's record, the level fit's values on the
        # selected pairs' records only (D9 on #318).
        assert all(fit["valid"] is True for fit in fit_rows)
        for k, fit in enumerate(fit_rows):
            if k not in selected:
                assert all(fit[x] is None for x in ("hedge_ratio", "mean", "standard_deviation"))
                continue
            test, moments = model.tests[k], model.moments[k]
            assert test is not None and moments is not None
            assert fit["hedge_ratio"] == approx(test.hedge_ratio)
            assert fit["mean"] == approx(moments[0])
            assert fit["standard_deviation"] == approx(moments[1])
        assert [r["constant"] for r in records] == [approx(c) for c in model.constants]
        assert [r["loading"] for r in records] == [approx(c[0]) for c in model.loadings]
    levels: dict[Any, list[dict[str, Any]]] = {}
    for row in traced.trace["levels"]:
        levels.setdefault(row["session"], []).append(row)
    signal_rows = signals(traced)
    decisions = sorted({session for session, _ in signal_rows})
    assert len(signal_rows) == len(decisions) * len(PAIRS)
    for session in decisions:
        current = [state for state in states if state[0] <= session]
        pair_state = current[-1] if current else None
        d = SESSIONS.index(session)
        valid_session = all(np.isfinite(closes[n][d]) for n in (*ELIGIBLE, FACTOR))
        decision_levels = levels[session]
        assert [r["instrument"] for r in decision_levels] == list(ELIGIBLE)
        if pair_state is None or not valid_session:
            assert all(r["cumulative_residual_return"] is None for r in decision_levels)
        else:
            expected = levels_at(closes, pair_state[1], model_params, d)
            assert [r["cumulative_residual_return"] for r in decision_levels] == [
                approx(v) for v in expected
            ]
        for k, pair in enumerate(PAIRS):
            row = signal_rows[(session, pair)]
            is_selected = pair_state is not None and k in pair_state[2]
            assert row["fit_session"] == (pair_state[0] if is_selected and pair_state else None)
            if not is_selected or not valid_session:
                assert row["z_score"] is None
                continue
            assert pair_state is not None
            counts["z_scores"] += 1
            z = frozen_z_score(closes, pair_state[1], model_params, k, d)
            assert row["z_score"] == approx(z)
    return counts


# --- The design runs ----------------------------------------------------------------------

CLOSES: Final = design_bars(SESSIONS, ELIGIBLE, FACTOR, seed=1)


@pytest.fixture(scope="module")
def run_05(tmp_path_factory: pytest.TempPathFactory) -> Traced:
    return traced_run(tmp_path_factory.mktemp("selection_05") / "data", CLOSES, params())


@pytest.fixture(scope="module")
def run_02(tmp_path_factory: pytest.TempPathFactory) -> Traced:
    strategy_params = params(pair_selection=selection(max_p_value="0.02"))
    return traced_run(tmp_path_factory.mktemp("selection_02") / "data", CLOSES, strategy_params)


@pytest.fixture(scope="module")
def run_n2(tmp_path_factory: pytest.TempPathFactory) -> Traced:
    strategy_params = params(pair_selection=selection(max_pairs=2))
    return traced_run(tmp_path_factory.mktemp("selection_n2") / "data", CLOSES, strategy_params)


@pytest.fixture(scope="module")
def run_n3(tmp_path_factory: pytest.TempPathFactory) -> Traced:
    strategy_params = params(pair_selection=selection(max_pairs=3))
    return traced_run(tmp_path_factory.mktemp("selection_n3") / "data", CLOSES, strategy_params)


def pair_of_open(traced: Traced, intent_id: str) -> int:
    """The index among the candidate pairs of the pair an intent's `open` carries."""
    record = open_record(traced.tables, intent_id)
    assert record.strategy_reference is not None
    legs = set(json.loads(record.strategy_reference)["legs"])
    (index,) = [k for k, pair in enumerate(PAIRS) if set(pair) == legs]
    return index


# --- the selection ------------------------------------------------------------------------
#
# The `cointegration` records equal the model's (statistic, p-value, hedge ratio, valid
# levels), in candidate-pair order, with `selected` on the lowest passing p-value and the
# `pair_selection` fit ID on every record. The refit of 2026-07-03 passes all three pairs
# (p 0.0139, 0.0027, 0.0234): the lowest is neither the first nor the last passing one, so
# the first passing pair, the highest p-value, a sorted `eligible` (other first legs), an
# `eligible` in another order, and a swapped orientation each change a record.


def test_each_refit_records_its_tests_and_selects_the_lowest_passing_p_value(
    run_05: Traced,
) -> None:
    counts = assert_run_follows_the_model(run_05, CLOSES, MODEL, 0.05)
    assert counts["adopted"] == 24 and counts["z_scores"] > 50
    selections = [[r["selected"] for r in rows] for rows in refit_rows(run_05).values()]
    # Non-vacuous: a refit where two or more pairs pass and the lowest is the middle one.
    middle = [
        k
        for k, rows in enumerate(refit_rows(run_05).values())
        if selections[k] == [False, True, False] and sum(r["p_value"] <= 0.05 for r in rows) >= 2
    ]
    assert middle


def test_an_open_carries_the_legs_and_hedge_ratio_of_the_selected_pair(run_05: Traced) -> None:
    opens = [r for r in run_05.trace["signal"] if r["action"] == "open"]
    assert len(opens) >= 10
    pairs_seen = set()
    for row in opens:
        intent_id = str(row["intent_id"])
        refit = row["fit_session"]
        model = model_of(CLOSES, refit)
        assert model is not None
        (selected,) = selected_pairs(model.tests, 0.05, 1)
        pairs_seen.add(selected)
        assert pair_of_open(run_05, intent_id) == selected
        test = model.tests[selected]
        assert test is not None
        sign = 1.0 if row["side"] == "long" else -1.0
        first, second = (Instrument(i) for i in PAIRS[selected])
        weights = open_weights(run_05.tables, intent_id)
        assert weights[first] == sign
        assert weights[second] == approx(-sign * test.hedge_ratio)
        reference = json.loads(open_record(run_05.tables, intent_id).strategy_reference or "")
        assert reference["hedge_ratio"] == approx(test.hedge_ratio)
        assert reference["refit_session"] == refit.isoformat()
        # Each leg's constant and loading are those of its own eligible instrument.
        assert set(reference["legs"]) == set(PAIRS[selected])
        for leg in PAIRS[selected]:
            column = ELIGIBLE.index(leg)
            assert reference["legs"][leg]["constant"] == approx(model.constants[column])
            assert reference["legs"][leg]["loadings"][FACTOR] == approx(model.loadings[column][0])
    assert pairs_seen == {1, 2}


# --- an empty selection (D8 on #318) ------------------------------------------------------
#
# With `max_p_value` 0.02 the refits of 2026-05-29 and 2026-06-12 test their pairs and none
# passes (min p 0.1209 and 0.1365). Each is adopted with the empty selection: `fit` valid
# with no values, the `cointegration` records with the refit's fit ID and no selected pair,
# and no fit session on the decisions until a later refit selects a pair. The intents pair-4
# (opened 05-28) and pair-6 (opened 06-11) are active across them and close under their own
# fitted state (a z-score exit on 05-29, the time stop on 06-18). Keeping the previous pair,
# `fit.valid` False and a missing fit ID each change a record.


def test_a_refit_that_selects_no_pair_is_adopted_and_clears_the_selection(run_02: Traced) -> None:
    counts = assert_run_follows_the_model(run_02, CLOSES, MODEL, 0.02)
    assert counts["empty"] >= 5 and counts["adopted"] > counts["empty"]
    signal = signals(run_02)
    assert all(signal[(date_of("2026-05-29"), pair)]["fit_session"] is None for pair in PAIRS)
    # Opens only under a selected pair.
    assert all(
        r["fit_session"] is not None for r in run_02.trace["signal"] if r["action"] == "open"
    )


def test_an_intent_exits_under_its_own_fitted_state_across_an_empty_selection(
    run_02: Traced,
) -> None:
    signal = signals(run_02)
    # The sessions at which no candidate pair is selected: an empty selection or no refit yet.
    unselected = {
        session
        for session in {s for s, _ in signal}
        if all(signal[(session, pair)]["fit_session"] is None for pair in PAIRS)
    }
    held = [
        r
        for r in run_02.trace["signal"]
        if r["session"] in unselected and r["exit_z_score"] is not None
    ]
    assert {str(r["intent_id"]) for r in held} >= {"pair-4", "pair-6"}
    # The refits of 2026-05-29 and 06-12 select no pair, across which pair-4 and pair-6 are
    # held: every candidate pair's decision has no fit session, and every `fit` record of the
    # call is adopted (`valid` True) with no values, so the test pins D8(b) on #318, not
    # merely a deselected pair.
    fit_records = [r for r in run_02.trace["fit"] if r["session"] in EMPTY_REFITS]
    assert len(fit_records) == len(EMPTY_REFITS) * len(PAIRS)
    assert all(
        r["valid"] is True
        and all(r[k] is None for k in ("hedge_ratio", "mean", "standard_deviation"))
        for r in fit_records
    )
    assert all(
        signal[(session, pair)]["fit_session"] is None for session in EMPTY_REFITS for pair in PAIRS
    )
    # pair-6's exit z-score on 2026-06-15 is the model's under its own refit (2026-06-05).
    row = next(r for r in held if r["session"] == date_of("2026-06-15"))
    own = model_of(CLOSES, date_of("2026-06-05"))
    assert own is not None
    pair = pair_of_open(run_02, "pair-6")
    expected = frozen_z_score(CLOSES, own, MODEL, pair, SESSIONS.index(date_of("2026-06-15")))
    assert row["exit_z_score"] == approx(expected)
    assert open_record(run_02.tables, "pair-6").session == date_of("2026-06-11")
    closed = [r for r in run_02.tables.audit_records if r.intent_id == "pair-6"]
    assert [r.session for r in closed] == [date_of("2026-06-11"), date_of("2026-06-18")]


def date_of(text: str) -> Session:
    return Session(date.fromisoformat(text))


EMPTY_REFITS: Final = (date_of("2026-05-29"), date_of("2026-06-12"))


# --- an open position across a refit that selects another pair (owner requirement) --------
#
# pair-8 opens on 2026-07-06 on (ZZ, MM) under the refit of 07-03. The refit of 07-10 selects
# (AA, MM), the only pair that passes (p 0.0252 against 0.1176 and 0.1606). pair-8 keeps its
# own fitted state and exits under it (its exit z-score is the model's under the (ZZ, MM) fit
# of 07-03, the (ZZ, MM) decision record has no fit session), but it blocks only its own pair
# (#319; D2 on #318 changed): (AA, MM) opens on 07-14 as pair-9 (long, z -1.4113 under the fit
# of 07-10) while pair-8 is active. pair-8 closes its own legs on 07-16 (time stop), pair-9
# on 07-24 (time stop), and the next open, pair-10 on 07-29, is on (AA, MM) with its hedge
# ratio. The old strategy-wide block (no open on 07-14), exits under the current fitted
# state, and a held pair's fit session set to the current refit each change one of these.


def test_an_intent_on_a_dropped_pair_does_not_block_a_selected_pair(run_05: Traced) -> None:
    signal = signals(run_05)
    day = date_of("2026-07-14")
    # pair-8 is (ZZ, MM) under the refit of 07-03; the current fitted state selects (AA, MM).
    assert pair_of_open(run_05, "pair-8") == 1
    held = signal[(day, ("ZZ", "MM"))]
    assert held["intent_id"] == "pair-8" and held["fit_session"] is None
    assert held["z_score"] is None and held["side"] is None and held["action"] == "none"
    own = model_of(CLOSES, date_of("2026-07-03"))
    assert own is not None
    d = SESSIONS.index(day)
    assert held["exit_z_score"] == approx(frozen_z_score(CLOSES, own, MODEL, 1, d))
    # (AA, MM) opens as pair-9 under the refit of 07-10, long, while pair-8 is active.
    new = signal[(day, ("AA", "MM"))]
    assert new["fit_session"] == date_of("2026-07-10")
    assert new["intent_id"] == "pair-9" and new["action"] == "open"
    assert new["side"] == "long" and new["blocked"] is None
    assert round(new["z_score"], 4) == -1.4113
    assert open_record(run_05.tables, "pair-9").session == day
    assert pair_of_open(run_05, "pair-9") == 2

    def close_of(intent_id: str) -> Session:
        return next(
            r.session
            for r in run_05.tables.audit_records
            if r.intent_id == intent_id and r.lifecycle.value == "close"
        )

    assert close_of("pair-8") == date_of("2026-07-16")
    assert close_of("pair-9") == date_of("2026-07-24")
    legs = {
        str(leg.instrument)
        for leg in run_05.tables.audit_legs
        if leg.intent_id == "pair-8" and leg.session == close_of("pair-8")
    }
    assert legs == {"ZZ", "MM"}
    # pair-10 opens on (AA, MM) on 07-29 with its hedge ratio under the fit of 07-24.
    assert open_record(run_05.tables, "pair-10").session == date_of("2026-07-29")
    assert pair_of_open(run_05, "pair-10") == 2
    last = model_of(CLOSES, date_of("2026-07-24"))
    assert last is not None and last.tests[2] is not None
    weights = open_weights(run_05.tables, "pair-10")
    first = weights[Instrument("AA")]
    assert first is not None
    assert weights[Instrument("MM")] == approx(-first * last.tests[2].hedge_ratio)
    assert round(signal[(date_of("2026-07-29"), ("AA", "MM"))]["z_score"], 4) == 1.0868


# --- a refit that is not adopted keeps the previous fitted state --------------------------
#
# MM has no bar on rows 160..175, so a refit whose window holds all of them has 45 valid
# sessions under the joint mask: the factor model fits (44 returns >= 40) but every candidate
# pair has fewer than `hedge.min_observations` 50 levels, so no pair has a valid level fit.
# The refit is not adopted: `fit` invalid, the `cointegration` records without values and fit
# ID, the fitted state of the last adopted refit stays (an empty selection adopted instead
# would clear it). MKT has no bar on rows 160..185, so the factor window holds too few
# returns; the same follows.


def test_a_refit_without_a_testable_pair_is_not_adopted_and_keeps_the_previous_state(
    tmp_path: Path,
) -> None:
    closes = {name: series.copy() for name, series in CLOSES.items()}
    closes["MM"][160:176] = np.nan
    hedge = {"kind": "ols", "lookback": 61, "min_observations": 50}
    traced = traced_run(tmp_path / "data", closes, params(hedge=hedge))
    model_params = replace(MODEL, hedge_min_observations=50)
    counts = assert_run_follows_the_model(traced, closes, model_params, 0.05)
    assert counts["not_adopted"] >= 3 and counts["adopted"] >= 10
    assert_not_adopted_refits_change_nothing(traced)


def assert_not_adopted_refits_change_nothing(traced: Traced) -> None:
    """The decision on the session of a refit that is not adopted has the fit session of the
    session before; at least one of them has a fitted state to keep."""
    signal = {key: r["fit_session"] for key, r in signals(traced).items()}
    sessions = sorted({session for session, _ in signal})
    kept = []
    for session, rows in refit_rows(traced).items():
        if any(r["fit_id"] is not None for r in rows):
            continue
        before = sessions[sessions.index(session) - 1]
        for pair in PAIRS:
            assert signal[(session, pair)] == signal[(before, pair)]
            kept.append(signal[(before, pair)])
    assert any(fit_session is not None for fit_session in kept)


def test_a_refit_with_too_few_factor_returns_is_not_adopted_and_keeps_the_previous_state(
    tmp_path: Path,
) -> None:
    closes = {name: series.copy() for name, series in CLOSES.items()}
    closes[FACTOR][160:186] = np.nan
    traced = traced_run(tmp_path / "data", closes, params())
    counts = assert_run_follows_the_model(traced, closes, MODEL, 0.05)
    assert counts["not_adopted"] >= 3 and counts["adopted"] >= 10
    assert_not_adopted_refits_change_nothing(traced)


def test_a_refit_in_which_only_some_pairs_have_a_level_fit_tests_those_and_is_adopted(
    tmp_path: Path,
) -> None:
    """MM has a flat close, so its residual returns are exactly 0 and its level is constant:
    the pairs (ZZ, MM) and (AA, MM) have no level fit while (ZZ, AA) is tested. The refit is
    adopted (D8 on #318), the two pairs without a level fit have a record with no values and the
    refit's fit ID, and (ZZ, AA) is selected iff it passes."""
    closes = {name: series.copy() for name, series in CLOSES.items()}
    closes["MM"] = np.full(len(SESSIONS), 100.0)
    traced = traced_run(tmp_path / "data", closes, params())
    sessions = refit_rows(traced)
    assert len(sessions) > 20
    selected_refits = 0
    for session, rows in sessions.items():
        model = model_of(CLOSES, session)
        assert model is not None
        expected = model.tests[0]
        assert expected is not None
        assert {r["fit_id"] for r in rows} == {f"pair_selection-{session.isoformat()}"}
        for row in rows[1:]:
            assert all(
                row[k] is None for k in ("hedge_ratio", "observations", "statistic", "p_value")
            )
        assert rows[0]["p_value"] == approx(expected.p_value)
        assert rows[0]["hedge_ratio"] == approx(expected.hedge_ratio)
        passes = expected.p_value <= 0.05
        assert [r["selected"] for r in rows] == [passes, False, False]
        selected_refits += passes
    assert selected_refits >= 3
    assert any(r["action"] == "open" for r in traced.trace["signal"])


# --- one validity mask over all eligible instruments and the factors ----------------------
#
# ZZ has no bar on rows 130..136, 150..152, 156 and 170. A session without ZZ's close is invalid for
# every pair, also for (AA, MM) which does not hold ZZ: its decision has no z-score, and a
# refit's window drops that session for every pair (the observations and statistics equal the
# model's, which masks jointly). A mask per pair would keep the session for (AA, MM).


def test_a_gap_in_an_unselected_eligible_instrument_invalidates_the_session_for_the_pair(
    tmp_path: Path,
) -> None:
    closes = {name: series.copy() for name, series in CLOSES.items()}
    for rows in (slice(130, 137), slice(150, 153), slice(156, 157), slice(170, 171)):
        closes["ZZ"][rows] = np.nan
    traced = traced_run(tmp_path / "data", closes, params())
    assert_run_follows_the_model(traced, closes, MODEL, 0.05)
    by_session = refit_rows(traced)
    gap_decisions = [
        r
        for r in traced.trace["signal"]
        if np.isnan(closes["ZZ"][SESSIONS.index(r["session"])])
        and (r["first_leg"], r["second_leg"]) == ("AA", "MM")
        and r["fit_session"] is not None
    ]
    others = [
        r
        for r in gap_decisions
        if [
            (x["first_leg"], x["second_leg"]) for x in by_session[r["fit_session"]] if x["selected"]
        ]
        == [("AA", "MM")]
    ]
    assert others and all(r["z_score"] is None for r in others)
    # A refit with the gap in its window has fewer valid levels than the window holds.
    assert any(r["observations"] < 61 for rows in by_session.values() for r in rows)


# --- the gate is `p <= max_p_value` -------------------------------------------------------


@pytest.mark.parametrize(
    ("p_value", "max_p_value", "expected"),
    [(0.25, "0.25", (0,)), (1.0, "1", (0,)), (0.2500001, "0.25", ())],
)
def test_a_pair_passes_with_a_p_value_equal_to_the_threshold(
    p_value: float, max_p_value: str, expected: tuple[int, ...]
) -> None:
    tests = [CointegrationTest(LevelFit(1.0, 0.0, 1.0), 50, 1.0, p_value)]
    assert select(tests, Decimal(max_p_value), 1) == expected


def test_ties_in_the_p_value_go_to_the_lower_statistic_then_the_earlier_pair() -> None:
    tests = [
        CointegrationTest(LevelFit(1.0, 0.0, 1.0), 50, -3.0, 0.01),
        CointegrationTest(LevelFit(1.0, 0.0, 1.0), 50, -4.0, 0.01),
        CointegrationTest(LevelFit(1.0, 0.0, 1.0), 50, -4.0, 0.01),
        None,
    ]
    assert select(tests, Decimal("0.05"), 1) == (1,)


@pytest.mark.parametrize(("max_pairs", "expected"), [(1, (3,)), (2, (1, 3)), (3, (1, 2, 3))])
def test_the_top_max_pairs_are_selected_in_candidate_order(
    max_pairs: int, expected: tuple[int, ...]
) -> None:
    """Ranking (p-value, statistic, index): (0.01, -5, 3), (0.01, -4, 1), (0.02, -2, 2),
    (0.03, -3, 0). The result is in candidate order, not rank order."""
    tests = [
        CointegrationTest(LevelFit(1.0, 0.0, 1.0), 50, statistic, p_value)
        for p_value, statistic in ((0.03, -3.0), (0.01, -4.0), (0.02, -2.0), (0.01, -5.0))
    ]
    assert select(tests, Decimal("0.05"), max_pairs) == expected


# --- `levels` and `factor_fit` per eligible instrument in the configured order ------------


def test_levels_and_factor_fit_have_a_record_per_eligible_instrument_in_configured_order(
    run_05: Traced,
) -> None:
    levels = run_05.trace["levels"]
    assert [r["instrument"] for r in levels] == list(ELIGIBLE) * (len(levels) // 3)
    factor_fit = run_05.trace["factor_fit"]
    assert [(r["instrument"], r["factor"]) for r in factor_fit] == [
        (e, FACTOR) for e in ELIGIBLE
    ] * (len(factor_fit) // 3)


# --- parameters refused before the run ID -------------------------------------------------

REFUSED = {
    "not a table": ("x", "pair_selection must be a table, got 'x'"),
    "unknown kind": (
        {"kind": "x"},
        "pair_selection: kind must be one of ['fixed', 'engle_granger'], got 'x'",
    ),
    "a key missing": (
        {"kind": "engle_granger", "eligible": ["ZZ", "AA"], "max_p_value": "0.05"},
        "pair_selection: parameters must be exactly ['eligible', 'kind', 'lags', "
        "'max_p_value', 'max_pairs'], got ['eligible', 'kind', 'max_p_value']",
    ),
    "a key of the other kind": (
        selection(pair=["ZZ", "AA"]),
        "pair_selection: parameters must be exactly ['eligible', 'kind', 'lags', "
        "'max_p_value', 'max_pairs'], got "
        "['eligible', 'kind', 'lags', 'max_p_value', 'max_pairs', 'pair']",
    ),
    "one eligible instrument": (
        selection(eligible=["ZZ"]),
        "pair_selection: eligible must be an array of at least two instrument IDs, got ('ZZ',)",
    ),
    "duplicates": (
        selection(eligible=["ZZ", "ZZ"]),
        "pair_selection: eligible must hold distinct instrument IDs, got ('ZZ', 'ZZ')",
    ),
    "a factor": (
        selection(eligible=["ZZ", "MKT"]),
        "factor_model: factors must not hold any of the eligible instruments ('ZZ', 'MKT'), "
        "got ('MKT',)",
    ),
    "not an array": (
        selection(eligible="ZZ"),
        "pair_selection: eligible must be an array of instrument IDs, got 'ZZ'",
    ),
    "lags -1": (selection(lags=-1), "pair_selection: lags must be >= 0, got -1"),
    "lags 1.5": (selection(lags=1.5), "pair_selection: lags must be an int, got 1.5"),
    "max_p_value 0": (
        selection(max_p_value="0"),
        "pair_selection: max_p_value must satisfy 0 < max_p_value <= 1, got Decimal('0')",
    ),
    "max_p_value 1.01": (
        selection(max_p_value="1.01"),
        "pair_selection: max_p_value must satisfy 0 < max_p_value <= 1, got Decimal('1.01')",
    ),
    "max_p_value a float": (
        selection(max_p_value=0.05),
        "pair_selection: max_p_value must be a Decimal or a str, got 0.05",
    ),
    "max_pairs missing": (
        {k: v for k, v in selection().items() if k != "max_pairs"},
        "pair_selection: parameters must be exactly ['eligible', 'kind', 'lags', "
        "'max_p_value', 'max_pairs'], got ['eligible', 'kind', 'lags', 'max_p_value']",
    ),
    "max_pairs 0": (selection(max_pairs=0), "pair_selection: max_pairs must be >= 1, got 0"),
    "max_pairs 1.5": (
        selection(max_pairs=1.5),
        "pair_selection: max_pairs must be an int, got 1.5",
    ),
    "max_pairs true": (
        selection(max_pairs=True),
        "pair_selection: max_pairs must be an int, got True",
    ),
    "a fixed pair of one": (
        {"kind": "fixed", "pair": ["ZZ"]},
        "pair_selection: pair must be an array of two instrument IDs, got ('ZZ',)",
    ),
}


@pytest.mark.parametrize("case", list(REFUSED))
def test_pair_selection_parameters_are_refused_before_the_run_id(case: str) -> None:
    group, message = REFUSED[case]
    with pytest.raises(RunConfigError) as error:
        normalize_run_config(config("a" * 64, params(pair_selection=group)))
    assert str(error.value).endswith(message)


def test_the_hedge_window_needs_two_lags_plus_three_levels() -> None:
    # lags 1: 2 * 1 + 3 = 5 is accepted, 4 is refused.
    hedge = {"kind": "ols", "lookback": 61}
    normalize_run_config(config("a" * 64, params(hedge=hedge | {"min_observations": 5})))
    with pytest.raises(RunConfigError) as error:
        normalize_run_config(config("a" * 64, params(hedge=hedge | {"min_observations": 4})))
    assert str(error.value).endswith(
        "hedge: min_observations must be >= 2 * pair_selection.lags + 3 (5), got 4"
    )
    # lags 3: 9 is accepted, 8 is refused.
    three = params(pair_selection=selection(lags=3))
    normalize_run_config(config("a" * 64, three | {"hedge": hedge | {"min_observations": 9}}))
    with pytest.raises(RunConfigError):
        normalize_run_config(config("a" * 64, three | {"hedge": hedge | {"min_observations": 8}}))


# --- an eligible instrument outside the universe fails the run ----------------------------


def test_an_eligible_instrument_outside_the_universe_fails_the_run(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars_of(SESSIONS, CLOSES))
    with pytest.raises(RunError, match=re.escape("not in the universe: MM")):
        run(config(snapshot_id, params(), instruments=("ZZ", "AA", FACTOR)), data_root=data_root)


# --- `eligible` keeps its configured order ------------------------------------------------


def test_the_normalized_group_keeps_the_order_of_eligible_and_so_do_the_run_config_ids() -> None:
    normalized = ResidualPairsTrading.normalize_params(as_run_params(params()))
    assert normalized["pair_selection"] == {
        "kind": "engle_granger",
        "eligible": ("ZZ", "AA", "MM"),
        "lags": 1,
        "max_p_value": Decimal("0.05"),
        "max_pairs": 1,
    }
    sorted_ids = normalize_run_config(
        config("a" * 64, params(pair_selection=selection(eligible=["AA", "MM", "ZZ"])))
    )
    configured = normalize_run_config(config("a" * 64, params()))
    assert normalized_group(sorted_ids)["eligible"] == ("AA", "MM", "ZZ")
    assert normalized_group(configured)["eligible"] == ("ZZ", "AA", "MM")
    assert sorted_ids.strategies[0].params != configured.strategies[0].params


def normalized_group(run_config: RunConfig) -> Mapping[str, Any]:
    group: Mapping[str, Any] = run_config.strategies[0].params["pair_selection"]  # type: ignore[assignment]  # a table
    return group


def as_run_params(strategy_params: Mapping[str, Any]) -> Mapping[str, Any]:
    """The parameters as the strategy receives them: arrays as tuples."""
    return normalize_run_config(config("a" * 64, strategy_params)).strategies[0].params


# --- under "fixed" the declared trace kinds are today's -----------------------------------


def test_under_fixed_no_cointegration_kind_is_declared() -> None:
    fixed = params(pair_selection={"kind": "fixed", "pair": ["ZZ", "AA"]})
    assert set(ResidualPairsTrading(as_run_params(fixed)).trace_kinds) == {
        "levels",
        "fit",
        "factor_fit",
        "signal",
        "z_threshold",
    }
    assert "cointegration" in ResidualPairsTrading(as_run_params(params())).trace_kinds


# --- perturbing the future leaves a refit's tests and selection unchanged -----------------
#
# Every close after the refit of 2026-07-03 (row 129) is scaled by a factor between 0.95 and
# 1.05. The `cointegration` and `fit` records of every refit up to that session are equal in
# the baseline and the perturbed run; the later ones differ (otherwise the perturbation
# would not reach the strategy). A test that reads data after the refit changes a record.


def test_perturbing_the_future_leaves_the_tests_of_a_refit_unchanged(tmp_path: Path) -> None:
    cut = SESSIONS.index(date_of("2026-07-03"))
    perturbed = {name: series.copy() for name, series in CLOSES.items()}
    factors = 1 + 0.05 * np.cos(1.3 * np.arange(len(SESSIONS) - cut - 1))
    for series in perturbed.values():
        series[cut + 1 :] *= factors
    baseline = traced_run(tmp_path / "baseline", CLOSES, params())
    changed = traced_run(tmp_path / "perturbed", perturbed, params())
    for kind in ("cointegration", "fit"):
        before = [r for r in baseline.trace[kind] if r["session"] <= SESSIONS[cut]]
        after = [r for r in changed.trace[kind] if r["session"] <= SESSIONS[cut]]
        assert before == after and before
    later = [r for r in baseline.trace["cointegration"] if r["session"] > SESSIONS[cut]]
    later_changed = [r for r in changed.trace["cointegration"] if r["session"] > SESSIONS[cut]]
    assert later != later_changed


# --- both kinds agree where the generalization must not matter ----------------------------
#
# With two eligible instruments in the pair's order and `max_p_value` 1, every refit with a
# valid level fit selects that pair: the intents, fills and result tables equal those of
# `"fixed"`. An error in the step from two to k columns, in the joint mask for two instruments
# or in the orientation changes a table.


def test_two_eligible_instruments_with_max_p_value_one_equal_the_fixed_pair(
    tmp_path: Path,
) -> None:
    fixed = params(pair_selection={"kind": "fixed", "pair": ["AA", "MM"]})
    both = params(pair_selection=selection(eligible=["AA", "MM"], max_p_value="1"))
    kinds = TRACE - {"cointegration"}
    expected = traced_run(tmp_path / "fixed", CLOSES, fixed, kinds=kinds)
    actual = traced_run(tmp_path / "engle_granger", CLOSES, both, kinds=kinds)
    assert expected.tables.audit_records
    assert actual.tables == expected.tables
    for kind in ("signal", "levels", "fit"):
        assert actual.trace[kind] == expected.trace[kind]


# --- known answer (ADR 0007) --------------------------------------------------------------
#
# The synthetic factor pair of `tests.synthetic_factor_pair` (n4, c9; hedge ratio 1.5, spread
# half-life 2) with its two factors and two independent random walks (d3, k8, steps of sd 0.02),
# `eligible` in the order d3, n4, k8, c9, a hedge window of 126 levels and lags 1: the six
# candidate pairs are tested at 100 weekly refits. The Monte Carlo of the PR of #318 (seeds
# 0-299 of the generator, the independent walks seeded 10000 + seed; the same run through Run)
# selected (n4, c9) at least 49 times in every seed (mean 93.1; seed 0: 93). The test demands
# 40; a selection that ignores the test, picks the highest p-value or the first pair selects
# it about 1 in 6 times or never.


def test_the_constructed_pair_is_selected_at_most_refits(tmp_path: Path) -> None:
    sessions = weekdays(date(2020, 1, 6), 750)
    a, b, market, sector = (Instrument(i) for i in ("n4", "c9", "m7", "s2"))
    bars = list(synthetic_factor_pair_bars(sessions, a, b, market, sector, seed=0))
    rng = np.random.default_rng(10_000)
    for name in ("d3", "k8"):
        close = 100 * np.exp(np.r_[0, np.cumsum(0.02 * rng.standard_normal(749))])
        bars += [
            Bar(Instrument(name), s, p, p, p, p, 1000.0)
            for s, p in zip(sessions, close.tolist(), strict=True)
        ]
    data_root = tmp_path / "data"
    snapshot_id = build_snapshot(data_root / "snapshots", sessions, bars)
    strategy_params = {
        "pair_selection": {
            "kind": "engle_granger",
            "eligible": ("d3", "n4", "k8", "c9"),
            "lags": 1,
            "max_p_value": "0.05",
            "max_pairs": 1,
        },
        "factor_model": {
            "kind": "wls",
            "factors": ("m7", "s2"),
            "return_type": "log",
            "lookback": 250,
            "min_observations": 250,
            "half_life": 126,
        },
        "eligibility_windows": {"first_sessions": {}, "last_sessions": {}},
        "hedge": {"kind": "ols", "lookback": 126, "min_observations": 126},
        "z_score": {"kind": "frozen"},
        "entry_conditions": ({"kind": "z_threshold", "entry_z": "1.0"},),
        "exit_z": "0.0",
        "exits": ({"kind": "time_stop", "sessions": 10, "cooldown": "none"},),
    }
    run_config = replace(
        config(snapshot_id, strategy_params),
        instruments=tuple(sorted(Instrument(i) for i in ("n4", "c9", "m7", "s2", "d3", "k8"))),
        history_start=sessions[0],
        period_start=sessions[250],
        period_end=sessions[749],
    )
    run_dir = run(run_config, data_root=data_root, trace=frozenset({"cointegration"})).run_dir
    rows = read_trace(run_dir, "selection", "cointegration").rows
    refits: dict[Any, list[dict[str, Any]]] = {}
    for row in rows:
        refits.setdefault(row["session"], []).append(row)
    assert len(refits) == 100
    hits = sum(
        any(r["selected"] and (r["first_leg"], r["second_leg"]) == ("n4", "c9") for r in rs)
        for rs in refits.values()
    )
    assert hits >= 40


# --- several spread positions at once (#319) ----------------------------------------------
#
# Expected values come from the independent scratch simulation of the PR description (the
# model of `tests.pair_selection_support`; one active intent per pair).


def test_each_refit_selects_the_top_max_pairs_passing_pairs(run_n2: Traced) -> None:
    counts = assert_run_follows_the_model(run_n2, CLOSES, MODEL, 0.05, 2)
    assert counts["adopted"] == 24 and counts["z_scores"] > 50
    # Non-vacuous: on 2026-07-03 all three pairs pass and the two lowest p-values, (ZZ, AA)
    # 0.0139 and (ZZ, MM) 0.0027, are selected, not (AA, MM) 0.0234.
    rows = refit_rows(run_n2)[date_of("2026-07-03")]
    assert [r["selected"] for r in rows] == [True, True, False]
    assert [round(r["p_value"], 4) for r in rows] == [0.0139, 0.0027, 0.0234]


def test_three_selected_pairs_open_on_one_decision_each_at_the_gross_notional(
    run_n3: Traced,
) -> None:
    day, next_day = date_of("2026-07-06"), date_of("2026-07-07")
    ids = ("pair-8", "pair-9", "pair-10")
    tables = run_n3.tables
    assert [r.intent_id for r in tables.audit_records if r.session == day] == list(ids)
    signal = signals(run_n3)
    for pair, intent_id in zip(PAIRS, ids, strict=True):
        row = signal[(day, pair)]
        assert (row["intent_id"], row["side"], row["action"]) == (intent_id, "short", "open")
    # Equal gross notional 10000 per pair, the legs of each pair's own hedge ratio.
    targets = {
        (leg.intent_id, str(leg.instrument)): leg.target
        for leg in tables.audit_legs
        if leg.session == day
    }
    assert targets == {
        ("pair-8", "ZZ"): -80,
        ("pair-8", "AA"): 90,
        ("pair-9", "ZZ"): -70,
        ("pair-9", "MM"): 93,
        ("pair-10", "AA"): -73,
        ("pair-10", "MM"): 86,
    }
    net: dict[str, int] = {}
    for order in tables.orders:
        if order.decision_session == day:
            net[str(order.instrument)] = net.get(str(order.instrument), 0) + order.quantity
    assert net == {"ZZ": -150, "AA": 17, "MM": 179}
    # AA is crossed by 73 between pair-8's +90 and pair-10's -73.
    crossed = {
        (a.intent_id, str(a.instrument), a.quantity)
        for a in tables.allocations
        if a.kind is AllocationKind.CROSSED and a.session == day
    }
    assert crossed == {("pair-8", "AA", 73), ("pair-10", "AA", -73)}
    # Every allocation of the decision is filled on the next session, a crossed one too.
    on_day = [a for a in tables.allocations if a.session == day]
    assert on_day and all(
        a.outcome is AllocationOutcome.FILLED and a.fill_session == next_day for a in on_day
    )
    # The decision of the next session sees the targets as filled: the intents are held, not
    # unwound, and nothing is closed or opened.
    assert {str(a.instrument): a.quantity for a in on_day if a.intent_id == "pair-10"} == {
        "AA": -73,
        "MM": 86,
    }
    assert [r for r in tables.audit_records if r.session == next_day] == []
    for pair, intent_id in zip(PAIRS, ids, strict=True):
        row = signal[(next_day, pair)]
        assert (row["intent_id"], row["action"]) == (intent_id, "none")
        assert row["blocked"] in (None, "active_intent")


def test_more_intents_than_max_pairs_can_be_active_after_a_refit(run_n2: Traced) -> None:
    opens = {
        r.intent_id: r.session
        for r in run_n2.tables.audit_records
        if r.lifecycle.value == "open" and r.intent_id in ("pair-8", "pair-9", "pair-10")
    }
    closes = {
        r.intent_id: r.session
        for r in run_n2.tables.audit_records
        if r.lifecycle.value == "close" and r.intent_id in ("pair-8", "pair-9", "pair-10")
    }
    assert opens == {
        "pair-8": date_of("2026-07-06"),
        "pair-9": date_of("2026-07-06"),
        "pair-10": date_of("2026-07-14"),
    }
    assert closes == {
        "pair-8": date_of("2026-07-16"),
        "pair-9": date_of("2026-07-16"),
        "pair-10": date_of("2026-07-24"),
    }
    # With `max_pairs` 2, three intents are active on 2026-07-15: pair-10 on (AA, MM) was
    # selected by the refit of 07-10 while pair-8 and pair-9 were held from the refit of 07-03.
    signal = signals(run_n2)
    day = date_of("2026-07-15")
    assert [signal[(day, pair)]["intent_id"] for pair in PAIRS] == ["pair-8", "pair-9", "pair-10"]


def test_a_time_stop_cooldown_blocks_only_its_own_pair(tmp_path: Path) -> None:
    exits = [{"kind": "time_stop", "sessions": 8, "cooldown": "until_refit"}]
    strategy_params = params(pair_selection=selection(max_pairs=2), exits=exits)
    traced = traced_run(tmp_path / "data", CLOSES, strategy_params)
    signal = signals(traced)
    # (ZZ, AA) is stopped on 2026-09-21 with the cooldown; (AA, MM) opens on 09-23 under
    # the refit of 09-18, long, not blocked.
    assert signal[(date_of("2026-09-21"), ("ZZ", "AA"))]["action"] == "close"
    row = signal[(date_of("2026-09-23"), ("AA", "MM"))]
    assert (row["action"], row["side"], row["blocked"]) == ("open", "long", None)
    assert row["fit_session"] == date_of("2026-09-18")
    assert round(row["z_score"], 3) == -1.053
    # Positive control: (AA, MM)'s own time stop on 07-24 blocks its entry on 07-29 and 07-30.
    assert signal[(date_of("2026-07-24"), ("AA", "MM"))]["action"] == "close"
    for day in ("2026-07-29", "2026-07-30"):
        blocked = signal[(date_of(day), ("AA", "MM"))]
        assert (blocked["side"], blocked["blocked"], blocked["action"]) == (
            "short",
            "cooldown",
            "none",
        )


def test_a_held_pair_selected_again_does_not_open_a_second_intent(run_05: Traced) -> None:
    """pair-1 opens on (AA, MM) under the fit of 2026-04-27; the refit of 05-01 selects
    (AA, MM) again with a new `hedge` fit, and the entry fires on 05-04 to 05-06: blocked by
    the active intent of the pair, not looked up by the current fit."""
    reference = json.loads(open_record(run_05.tables, "pair-1").strategy_reference or "")
    assert reference["refit_session"] == "2026-04-27" and pair_of_open(run_05, "pair-1") == 2
    signal = signals(run_05)
    for day, z in (("2026-05-04", 2.1312), ("2026-05-05", 1.4141), ("2026-05-06", 2.5154)):
        row = signal[(date_of(day), ("AA", "MM"))]
        assert row["fit_session"] == date_of("2026-05-01")
        assert round(row["z_score"], 4) == z
        assert (row["side"], row["blocked"], row["intent_id"], row["action"]) == (
            "short",
            "active_intent",
            "pair-1",
            "none",
        )
    assert not [
        r
        for r in run_05.tables.audit_records
        if date_of("2026-05-04") <= r.session <= date_of("2026-05-06")
    ]


def test_an_unwound_intent_blocks_only_its_own_pair(tmp_path: Path) -> None:
    """pair-20 opens on (ZZ, MM) on 2026-10-05; ZZ's open on 10-06 is missing, so its ZZ
    allocation expires and pair-20 is unwound on 10-06, while (ZZ, AA) and (AA, MM) open."""
    day = date_of("2026-10-06")
    bars = [
        Bar(b.instrument, b.session, None, b.high, b.low, b.close, b.volume)
        if (b.instrument, b.session) == (Instrument("ZZ"), day)
        else b
        for b in bars_of(SESSIONS, CLOSES)
    ]
    data_root = tmp_path / "data"
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars)
    strategy_params = params(pair_selection=selection(max_pairs=3))
    run_dir = run(config(snapshot_id, strategy_params), data_root=data_root, trace=TRACE).run_dir
    tables = read_run_result(run_dir).tables
    rows = read_trace(run_dir, "selection", "signal").rows
    on_day = [
        (r.intent_id, r.lifecycle.value, r.exit_reason)
        for r in tables.audit_records
        if r.session == day
    ]
    # In candidate-pair order: pair-21 on (ZZ, AA), the unwind of pair-20 on (ZZ, MM), pair-22
    # on (AA, MM).
    assert on_day == [
        ("pair-21", "open", None),
        ("pair-20", "close", "unwind"),
        ("pair-22", "open", None),
    ]
    # Positive control: the entry on (ZZ, MM) fires (short, z 2.1478) and is blocked by the
    # unwind of its own pair.
    (row,) = [
        r for r in rows if r["session"] == day and (r["first_leg"], r["second_leg"]) == ("ZZ", "MM")
    ]
    assert (row["side"], row["blocked"]) == ("short", "unwind")
    assert row["z_score"] == pytest.approx(2.1478, abs=5e-5)


def test_the_entry_condition_records_carry_the_legs_of_their_pair(tmp_path: Path) -> None:
    """Each `z_threshold` record has the legs of the pair whose `signal` record of the same
    decision holds the same entry z-score (#319)."""
    traced = traced_run(
        tmp_path / "data",
        CLOSES,
        params(pair_selection=selection(max_pairs=3)),
        kinds=TRACE | {"z_threshold"},
    )
    signal = signals(traced)
    rows = traced.trace["z_threshold"]
    assert len(rows) > 100
    assert {(r["first_leg"], r["second_leg"]) for r in rows} == set(PAIRS)
    for row in rows:
        key = (row["session"], (row["first_leg"], row["second_leg"]))
        assert row["z_score"] == signal[key]["z_score"]
