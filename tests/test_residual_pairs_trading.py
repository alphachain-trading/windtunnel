"""ResidualPairsTrading through Run, on hand-built synthetic snapshots (#195; ADR 0007).

The pair is (BBB, AAA), the factors MKT (case a) or MKT and SEC (case b). Every path is
designed as log returns of the total-return index between an instrument's own valid
sessions; a close follows from the one before it as close_t = close_p · exp(r) - D, with
D the cash dividend whose ex-session is t, so the total-return index chains exactly the
designed returns. Open = close, so a fill takes the session's own value. Refits run at
the period start, Friday 03-13, and on the last session of each ISO week.

Parameters: `factor_model` with `lookback` 6, `min_observations` 4 (5 with the factors MKT
and SEC: number of factors + 3), `half_life` 1 and `return_type` "log"; `hedge` the factor
window (lookback 7, min_observations 5);
`z_score` "frozen"; `entry_z` 2 (of its `z_threshold`), `exit_z` 0.5. The refit window of 03-13 is
03-05..03-13; one instrument has no bar on 03-10, so its returns end on 03-06, 03-09,
03-11 (over the gap), 03-12 and 03-13, with ages 5, 4, 2, 1, 0 calendar sessions and
weights 1/32, 1/16, 1/4, 1/2, 1.

Each leg's window return is its constant plus its loadings times the factor returns plus
a designed residual e with Σ w·e = 0 and Σ w·f·e = 0 for every factor f (exact in
fractions), so the weighted regression returns the designed constants and loadings, and
the residual levels are the cumulative sums of e. Expected hedge ratio, mean and standard
deviation (ddof 1) of the level fit and the z-scores are derived from those levels; an
independent scratch model (numpy WLS by the normal equations) gave the values below and
shows each wrong implementation named in the comments changing at least one of them.

The hedge's own window (#214) has its own hand cases on case c: case a's constants and
loadings with residuals reshaped so that the levels of a hedge window shorter than the
factor window spread (case a's levels in 03-09..03-13 are nearly collinear). Its expected
values and the margins of each wrong implementation come from the same kind of independent
scratch model, which takes the hedge window as the last `hedge.lookback` calendar sessions.
Test 4 of #214, the bound D9, is a case of the refusals (test 7).

The rolling z-score statistics (#215) have their own hand cases on case a with sessions
before 03-05 (pre-history, D10 on #215), so that the z-score window reaches before the
factor window. Their expected values and the margins of each wrong implementation come
from an independent scratch model (numpy, without windtunnel; the scratch script is in the
PR of #215) that builds the levels of D14 on #212 forward and backward from the anchor.

A RuntimeWarning is an error in this module (as in `test_pairs_trading`).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import pytest

from tests.cost_configs import ZERO_BORROW, ZERO_COMMISSION, ZERO_SLIPPAGE
from tests.synthetic_snapshots import build_snapshot
from tests.test_pairs_trading import (
    CLOSE,
    EXPIRED,
    FILLED,
    OPEN,
    PASSED,
    REL,
    Traced,
    allocations,
    assert_actions_follow_the_audit_trail,
    closes,
    filled,
    open_record,
    open_weights,
    records,
    row_at,
    time_stop,
    traced,
)
from tests.test_run_preconditions import assert_fails_without_run_result
from tests.test_walking_skeleton import run_leaves_nothing
from windtunnel.components.borrow.flat_borrow import FlatBorrow
from windtunnel.components.commission.ibkr_fixed import IbkrFixed
from windtunnel.components.slippage.fixed_bps import FixedBpsSlippage
from windtunnel.cost_model import RoundTripLeg, round_trip_cost
from windtunnel.kernel import (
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
    price_from_float,
)
from windtunnel.persistence import read_run_result
from windtunnel.run import RunError, run, run_config_id
from windtunnel.run.normalization import normalize_run_config
from windtunnel.snapshot import Bar, Dividend, read_snapshot

pytestmark = pytest.mark.filterwarnings("error::RuntimeWarning")

RESIDUAL_PAIRS_TRADING: Final = "windtunnel.components.strategy:ResidualPairsTrading"
AAA, BBB, MKT, SEC = (Instrument(i) for i in ("AAA", "BBB", "MKT", "SEC"))
LEGS: Final = (BBB, AAA)
INSTRUMENTS: Final = (AAA, BBB, MKT, SEC)


def day(d: int) -> Session:
    return Session(date(2026, 3, d))


HISTORY_START: Final = day(5)


# --- The designed window of the refit of 03-13 -------------------------------------------

WINDOW_ENDS: Final = (day(6), day(9), day(11), day(12), day(13))
GAP: Final = day(10)
FACTOR_WINDOW: Final = {
    MKT: (0.02, -0.01, 0.03, -0.02, 0.0),
    SEC: (-0.01, -0.01, 0.03, -0.01, 0.01),
}


@dataclass(frozen=True, slots=True)
class LegModel:
    constant: float
    loadings: Mapping[Instrument, float]
    # The designed residuals of the window returns, by WINDOW_ENDS.
    residuals: tuple[float, ...]


# Case a: Σ w·e = 0 and Σ w·MKT·e = 0, e.g. for BBB
#   0.004/32 - 0.003/16 + 0.002/4 + 0.0019375/2 - 0.00140625 = 0 and
#   0.02·0.004/32 + 0.01·0.003/16 + 0.03·0.002/4 - 0.02·0.0019375/2 = 0.
CASE_A: Final = {
    BBB: LegModel(0.001, {MKT: 1.2}, (0.004, -0.003, 0.002, 0.0019375, -0.00140625)),
    AAA: LegModel(-0.002, {MKT: 0.8}, (-0.002, 0.005, -0.004, -0.0034375, 0.00246875)),
}
# Case b: in addition Σ w·SEC·e = 0.
CASE_B: Final = {
    BBB: LegModel(0.001, {MKT: 1.2, SEC: 0.5}, (0.004, -0.003, -0.00125, -0.0005, 0.000625)),
    AAA: LegModel(-0.002, {MKT: 0.8, SEC: -0.3}, (-0.002, 0.005, -0.00025, -0.000625, 0.000125)),
}
# Case c (#214): case a's constants and loadings; the first three residuals per leg chosen,
# the last two solved from Σ w·e = 0 and Σ w·MKT·e = 0 (exact in fractions).
CASE_C: Final = {
    BBB: LegModel(0.001, {MKT: 1.2}, (-0.005, -0.005, -0.002, -0.0015, 0.00171875)),
    AAA: LegModel(-0.002, {MKT: 0.8}, (-0.005, -0.005, 0.002, 0.0015, -0.00078125)),
}
FIRST_LOG_CLOSE: Final = {BBB: 4.0, AAA: 3.5, MKT: 6.0, SEC: 3.0}
# An instrument with a bar on 03-10 splits its return over the gap into these two parts.
GAP_SPLIT: Final = {BBB: 0.007, AAA: -0.006, MKT: 0.011, SEC: 0.004}
# A dividend on a leg (BBB, ex 03-11, over the gap) and on a factor (MKT, ex 03-12).
WINDOW_DIVIDENDS: Final = {(BBB, day(11)): 0.5, (MKT, day(12)): 2.0}


@dataclass(frozen=True, slots=True)
class Step:
    """A session after 03-13: the legs' residual returns and the factor returns."""

    bbb: float
    aaa: float
    mkt: float
    sec: float = 0.0


# Test 1: from the anchor (03-13) the BBB residual moves -0.004, +0.0005, +0.0035.
STEPS_1: Final = {
    day(16): Step(-0.004, 0.0, 0.0005, 0.0004),
    day(17): Step(0.0005, 0.0, 0.002, -0.001),
    day(18): Step(0.0035, 0.0, -0.001, 0.002),
    day(19): Step(0.0, 0.0, 0.001, 0.001),
}


@dataclass(frozen=True, slots=True)
class PreHistory:
    """Sessions before 03-05 (D10 on #215): the first one, and per later session up to and
    including 03-05 the return ending there, as a Step under the case's model. The closes of
    03-05 on are those of the design without pre-history, up to float rounding."""

    first: Session
    steps: Mapping[Session, Step]


@dataclass(frozen=True, slots=True)
class Design:
    model: Mapping[Instrument, LegModel]
    steps: Mapping[Session, Step]
    # The instrument without a bar on 03-10.
    gap_on: Instrument = AAA
    # Sessions after 03-13 on which instruments have no bar.
    missing: Mapping[Session, frozenset[Instrument]] = field(default_factory=dict)
    # A bar whose open is null (its close stays valid).
    null_open: tuple[Instrument, Session] | None = None
    # Cash dividends after the designed window, by instrument and ex-session (#197).
    later_dividends: Mapping[tuple[Instrument, Session], float] = field(default_factory=dict)
    # Sessions before 03-05; `missing` applies to them too (D10 on #215).
    before: PreHistory | None = None


def designed_returns(design: Design) -> dict[Instrument, dict[Session, float | None]]:
    """Each instrument's log return from its previous own bar to each session, None where
    it has no bar; the first session (03-05, or the pre-history's first) holds the log
    close."""
    out: dict[Instrument, dict[Session, float | None]] = {i: {} for i in INSTRUMENTS}
    carried: dict[Instrument, float] = {}

    def joint(
        factor_returns: Mapping[Instrument, float], residual: Mapping[Instrument, float]
    ) -> dict[Instrument, float]:
        returns = dict(factor_returns)
        for leg in LEGS:
            m = design.model[leg]
            explained = sum(b * factor_returns[f] for f, b in m.loadings.items())
            returns[leg] = m.constant + explained + residual[leg]
        return returns

    def add(session: Session, step: Step) -> None:
        returns = joint({MKT: step.mkt, SEC: step.sec}, {BBB: step.bbb, AAA: step.aaa})
        for i in INSTRUMENTS:
            if i in design.missing.get(session, frozenset()):
                out[i][session] = None
                carried[i] = carried.get(i, 0.0) + returns[i]
            else:
                out[i][session] = returns[i] + carried.pop(i, 0.0)

    if design.before is None:
        for i in INSTRUMENTS:
            out[i][day(5)] = FIRST_LOG_CLOSE[i]
    else:
        for session, step in sorted(design.before.steps.items()):
            add(session, step)
        for i in INSTRUMENTS:
            # The first close is chosen so that 03-05's log close is FIRST_LOG_CLOSE.
            chained = sum(r for r in out[i].values() if r is not None)
            out[i][design.before.first] = FIRST_LOG_CLOSE[i] - chained
    for k, end in enumerate(WINDOW_ENDS):
        factors = {f: values[k] for f, values in FACTOR_WINDOW.items()}
        returns = joint(factors, {leg: design.model[leg].residuals[k] for leg in LEGS})
        for i in INSTRUMENTS:
            if end != day(11):
                out[i][end] = returns[i]
            elif i == design.gap_on:
                out[i][GAP], out[i][end] = None, returns[i]
            else:
                out[i][GAP], out[i][end] = GAP_SPLIT[i], returns[i] - GAP_SPLIT[i]
    for session, step in sorted(design.steps.items()):
        add(session, step)
    return out


def snapshot(data_root: Path, design: Design) -> str:
    bars: list[Bar] = []
    cash_by_key = WINDOW_DIVIDENDS | dict(design.later_dividends)
    dividends = [Dividend(i, s, cash) for (i, s), cash in cash_by_key.items()]
    for i, by_session in designed_returns(design).items():
        close: float | None = None
        for session, r in sorted(by_session.items()):
            if r is None:
                continue
            cash = cash_by_key.get((i, session), 0.0)
            close = math.exp(r) if close is None else close * math.exp(r) - cash
            open_ = None if design.null_open == (i, session) else close
            bars.append(Bar(i, session, open_, close, close, close, 1000.0))
    sessions = tuple(sorted({b.session for b in bars}))
    return build_snapshot(data_root / "snapshots", sessions, bars, dividends)


def factor_model(two_factors: bool = False, **changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "kind": "wls",
        "factors": ["MKT", "SEC"] if two_factors else ["MKT"],
        "return_type": "log",
        "lookback": 6,
        "min_observations": 5 if two_factors else 4,
        "half_life": 1,
    }
    return base | changes


def ols_factor_model(two_factors: bool = False, **changes: Any) -> dict[str, Any]:
    """The group of kind `"ols"`: that of `factor_model` without `half_life` (#286); a
    `half_life` passed in `changes` is kept."""
    base = {k: v for k, v in factor_model(two_factors).items() if k != "half_life"}
    return base | {"kind": "ols"} | changes


def hedge(**changes: Any) -> dict[str, Any]:
    # The factor window: lookback = factor_model.lookback + 1, the bound of D9 on #212.
    return {"kind": "ols", "fit_on": "levels", "lookback": 7, "min_observations": 5} | changes


def params(two_factors: bool = False, **changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "pair_selection": {"kind": "fixed", "pair": ["BBB", "AAA"]},
        "factor_model": factor_model(two_factors),
        "sectors": [],
        "eligibility_windows": {"first_sessions": {}, "last_sessions": {}},
        "hedge": hedge(),
        "z_score": {"kind": "frozen"},
        "entry_conditions": [{"kind": "z_threshold", "entry_z": "2"}],
        "exit_z": "0.5",
        "exits": [],
    }
    return base | changes


def windows(
    first: Mapping[str, Any] | None = None, last: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """The parameter `eligibility_windows` (#395): the tables of first and last sessions."""
    return {"first_sessions": dict(first or {}), "last_sessions": dict(last or {})}


def config(
    snapshot_id: str,
    period_end: Session,
    strategy_params: dict[str, Any],
    history_start: Session = HISTORY_START,
) -> RunConfig:
    return RunConfig(
        config_schema_version=1,
        snapshot_id=snapshot_id,
        instruments=INSTRUMENTS,
        history_start=history_start,
        period_start=day(13),
        period_end=period_end,
        fill_convention=FillConvention(1, PriceField.OPEN),
        backend="native",
        initial_capital=InitialCapital(Decimal("100000.00"), "USD"),
        strategies=(
            StrategyEntry(
                id="residual_pairs",
                component=RESIDUAL_PAIRS_TRADING,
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


def tables_of(data_root: Path, run_config: RunConfig) -> ResultTables:
    return read_run_result(run(run_config, data_root=data_root).run_dir).tables


def reference(tables: ResultTables, intent_id: str) -> dict[str, Any]:
    """The open's strategy reference, parsed; its layout is the canonical one (D6)."""
    text = open_record(tables, intent_id).strategy_reference
    assert text is not None
    parsed: dict[str, Any] = json.loads(text)
    assert text == json.dumps(parsed, sort_keys=True, separators=(",", ":"))
    assert set(parsed) == {"hedge_ratio", "legs", "mean", "refit_session", "standard_deviation"}
    return parsed


def assert_model(parsed: dict[str, Any], model: Mapping[Instrument, LegModel]) -> None:
    """The reference's constants and loadings are the designed ones, keyed by ID."""
    assert set(parsed["legs"]) == {"BBB", "AAA"}
    for leg, m in model.items():
        got = parsed["legs"][str(leg)]
        assert set(got) == {"constant", "loadings"}
        assert got["constant"] == pytest.approx(m.constant, rel=REL)
        assert got["loadings"] == {str(f): pytest.approx(b, rel=REL) for f, b in m.loadings.items()}


def assert_fit(parsed: dict[str, Any], refit: Session, beta: float, mean: float, sd: float) -> None:
    assert parsed["refit_session"] == refit.isoformat()
    assert parsed["hedge_ratio"] == pytest.approx(beta, rel=REL)
    assert parsed["mean"] == pytest.approx(mean, rel=REL)
    assert parsed["standard_deviation"] == pytest.approx(sd, rel=REL)


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


# --- Test 1: exact loadings and residual levels ------------------------------------------
#
# The window holds a leg gap (AAA has no bar on 03-10), a dividend on BBB (ex 03-11, in
# the multi-session return) and on MKT (ex 03-12).
# Case a: residual levels at 03-05, 06, 09, 11, 12, 13
#   BBB 0, 0.004, 0.001, 0.003, 0.0049375, 0.00353125;
#   AAA 0, -0.002, 0.003, -0.001, -0.0044375, -0.00196875.
#   Level fit: β = -0.6274041390, mean 0.0020749070, sd 0.0010535602.
#   z (BBB steps -0.004, +0.0005, +0.0035): 03-13 +0.210; 03-16 -3.587: open long;
#   03-17 -3.112; 03-18 +0.210: close.
# Case b: levels BBB 0, 0.004, 0.001, -0.00025, -0.00075, -0.000125;
#   AAA 0, -0.002, 0.003, 0.00275, 0.002125, 0.00225.
#   Level fit: β = -0.6693427677, mean 0.0015522350, sd 0.0011457582.
#   z: 03-13 -0.149; 03-16 -3.641: open long; 03-17 -3.204; 03-18 -0.149: close.
# Each wrong implementation changes the constants or loadings and the level fit (scratch
# model, case a / case b): equal weights c (0.00143, -0.00208) / (0.00076, -0.00133);
# age in rows instead of calendar sessions c (0.00098, -0.00188) / (0.00115, -0.00182);
# no constant c 0, β -0.611 / -0.649; a leg's loadings on the other leg β -0.995 / -0.992;
# price instead of total returns c (0.00071, -0.00112) / (0.00153, -0.00072); simple
# instead of log returns β -0.636 / -0.643; case b with SEC dropped: one loading per leg,
# β -1.366.

CASES: Final = {
    "a": (CASE_A, False, (-0.6274041390123316, 0.0020749070390756936, 0.001053560152839695)),
    "b": (CASE_B, True, (-0.6693427677235693, 0.0015522349979587308, 0.0011457582381985566)),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_fit_recovers_the_designed_loadings_and_residual_levels(
    data_root: Path, case: str
) -> None:
    model, two_factors, (beta, mean, sd) = CASES[case]
    snapshot_id = snapshot(data_root, Design(model, STEPS_1))
    tables = tables_of(data_root, config(snapshot_id, day(19), params(two_factors)))
    assert records(tables) == [
        ("pair-1", day(16), OPEN, PASSED),
        ("pair-1", day(18), CLOSE, PASSED),
    ]
    parsed = reference(tables, "pair-1")
    assert_model(parsed, model)
    assert_fit(parsed, day(13), beta, mean, sd)
    assert open_weights(tables, "pair-1") == {BBB: 1.0, AAA: pytest.approx(-beta, rel=REL)}


# --- Test 2: a factor gap gives one multi-session return ---------------------------------
#
# Case a with MKT instead of AAA without a bar on 03-10. The mask is joint, so the
# returns at the valid sessions are those of test 1 and so are all expected values.
# Two returns deleted without the multi-session one: c (-0.00004, 0.00009), β -0.827, no
# close; forward fill: c (0.00034, -0.00136), β -1.056; a validity mask per instrument:
# c (-0.00012, -0.00104), β -0.869; age from the return's start session: c (0.00076,
# -0.00151), β -0.662, no close.


def test_a_factor_gap_gives_one_multi_session_return(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_1, gap_on=MKT))
    tables = tables_of(data_root, config(snapshot_id, day(19), params()))
    assert records(tables) == [
        ("pair-1", day(16), OPEN, PASSED),
        ("pair-1", day(18), CLOSE, PASSED),
    ]
    parsed = reference(tables, "pair-1")
    assert_model(parsed, CASE_A)
    assert_fit(parsed, day(13), *CASES["a"][2])


# --- Test 3: the model is frozen for an open intent --------------------------------------
#
# Case a, entry on 03-16 as in test 1; the BBB residual then moves +0.0005, +0.0005,
# +0.0004, -0.0003, +0.0006, +0.003 with MKT moving, so z under the fit of 03-13 is
# 03-17 -3.112, 03-18 -2.638, 03-19 -2.079, 03-20 -2.483, 03-23 -1.914, 03-24 +0.934:
# close on 03-24. The refit of 03-20 changes the model: c (0.000993, -0.001898),
# b (1.278, 0.871), β -1.726, mean -0.000521, sd 0.001514.
# The latest fit for the open intent closes on 03-20; the levels re-anchored at the
# anchor of 03-20 never close; loadings re-estimated in `decide` open on 03-18.

STEPS_3: Final = dict(STEPS_1) | {
    day(18): Step(0.0005, 0.0, -0.001),
    day(19): Step(0.0004, 0.0003, 0.003),
    day(20): Step(-0.0003, -0.0002, -0.004),
    day(23): Step(0.0006, 0.0, 0.002),
    day(24): Step(0.003, 0.0, -0.002),
    day(25): Step(0.0, 0.0, 0.001),
}


def test_an_open_intent_keeps_the_model_of_its_entry(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_3))
    tables = tables_of(data_root, config(snapshot_id, day(25), params()))
    assert records(tables) == [
        ("pair-1", day(16), OPEN, PASSED),
        ("pair-1", day(24), CLOSE, PASSED),
    ]
    assert_fit(reference(tables, "pair-1"), day(13), *CASES["a"][2])


# The trace kind `signal` of the pair signal (#226): in the path above, the refit of 03-20
# replaces the current fitted state while pair-1 is held, so from 03-20 the entry z-score
# under it differs from the exit z-score under the intent's fit of 03-13. Without the kind
# declared, the selection {signal} fails the run before the first step
# (`test_a_selected_kind_no_component_declares_fails_the_run` in `tests/test_trace.py`).


def test_the_signal_trace_kind_is_stored(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_3))
    traced_run = traced(data_root, config(snapshot_id, day(25), params()), frozenset({"signal"}))
    assert_actions_follow_the_audit_trail(traced_run)
    rows = traced_run.trace["signal"]
    for session in (day(20), day(23)):
        row = row_at(rows, session)
        assert (row["fit_session"], row["intent_id"]) == (day(20), "pair-1")
        assert row["z_score"] != row["exit_z_score"]


# --- Test 4: a decision session without a valid factor close -----------------------------
#
# Case a with a time stop of 2 sessions (cooldown none). MKT has no bar on 03-16, 03-18 and
# 03-19: no entry on 03-16 (z -3.587 with its bar), open on 03-17 (z -3.354: one return
# 03-13..03-17 with one constant), no z-score exit on 03-18, time stop on 03-19.
# Positive controls: with MKT's bar on 03-16 the path is test 1's (open 03-16, z-score exit
# 03-18); with MKT's bar on 03-18, z there is -0.032 and the z-score exit fires.
# MKT forward-filled at the decision session: open 03-16, close 03-18.

FACTOR_GAPS: Final = {
    "no MKT bar on 16, 18, 19": (
        (day(16), day(18), day(19)),
        [("pair-1", day(17), OPEN, PASSED), ("pair-1", day(19), CLOSE, PASSED)],
    ),
    "control: MKT bar on 16": (
        (day(18), day(19)),
        [("pair-1", day(16), OPEN, PASSED), ("pair-1", day(18), CLOSE, PASSED)],
    ),
    "control: MKT bar on 18": (
        (day(16), day(19)),
        [("pair-1", day(17), OPEN, PASSED), ("pair-1", day(18), CLOSE, PASSED)],
    ),
}


@pytest.mark.parametrize("variant", list(FACTOR_GAPS))
def test_a_decision_session_without_a_factor_close_gives_no_entry_and_no_z_score_exit(
    data_root: Path, variant: str
) -> None:
    sessions, expected = FACTOR_GAPS[variant]
    missing = {s: frozenset({MKT}) for s in sessions}
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_1, missing=missing))
    strategy_params = params(exits=[time_stop(2, "none")])
    tables = tables_of(data_root, config(snapshot_id, day(19), strategy_params))
    assert records(tables) == expected


# --- Test 5: minimum history, and min_observations counts returns -----------------------
#
# Case a; min_history = factor_model.min_observations + 1 = 5. History from 03-10:
# [03-10, 03-13] holds 4 sessions and the run fails. From 03-09: 5 sessions pass; the
# window 03-09..03-13 has 4 valid sessions (AAA has no bar on 03-10), 3 returns <
# factor_model.min_observations, so no fit and no intent (a level count of
# factor_model.min_observations instead of hedge.min_observations fits and opens on
# 03-16). From 03-06: 4 returns, a valid fit (β -0.556), open 03-16, close 03-18.


def test_a_history_of_min_observations_sessions_fails(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_1))
    assert_fails_without_run_result(
        config(snapshot_id, day(19), params(), history_start=day(10)),
        data_root,
        RunError,
        re.escape(
            "[history_start, period_start] = [2026-03-10, 2026-03-13] holds 4 sessions, "
            "the strategy needs min_history 5"
        ),
    )


def test_a_history_of_min_observations_sessions_fails_under_ols(data_root: Path) -> None:
    # As under "wls", min_history is min_observations + 1 = 5; the hedge's 3 is below it, so
    # a min_history without the factor model's term (3) would let this history run.
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_1))
    strategy_params = params(factor_model=ols_factor_model(), hedge=hedge(min_observations=3))
    assert_fails_without_run_result(
        config(snapshot_id, day(19), strategy_params, history_start=day(10)),
        data_root,
        RunError,
        re.escape(
            "[history_start, period_start] = [2026-03-10, 2026-03-13] holds 4 sessions, "
            "the strategy needs min_history 5"
        ),
    )


@pytest.mark.parametrize(
    ("history_start", "expected"),
    [
        (day(9), []),
        (day(6), [("pair-1", day(16), OPEN, PASSED), ("pair-1", day(18), CLOSE, PASSED)]),
    ],
)
def test_a_refit_needs_min_observations_returns(
    data_root: Path, history_start: Session, expected: list[Any]
) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_1))
    run_config = config(snapshot_id, day(19), params(), history_start=history_start)
    assert records(tables_of(data_root, run_config)) == expected


# --- Test 6: unwind of an expired leg ----------------------------------------------------
#
# Test 1 case a with a null open of AAA on 03-17: the open of 03-16 fills BBB at the open
# of 03-17 and AAA's allocation expires; the decision of 03-17 closes the intent, which
# fills BBB at the open of 03-18.


def test_an_expired_leg_of_an_open_is_closed_at_the_next_decision(data_root: Path) -> None:
    design = Design(CASE_A, STEPS_1, null_open=(AAA, day(17)))
    snapshot_id = snapshot(data_root, design)
    tables = tables_of(data_root, config(snapshot_id, day(18), params()))
    assert records(tables) == [
        ("pair-1", day(16), OPEN, PASSED),
        ("pair-1", day(17), CLOSE, PASSED),
    ]
    assert allocations(tables, "pair-1") == [
        (day(16), AAA, EXPIRED, day(17)),
        (day(16), BBB, FILLED, day(17)),
        (day(17), BBB, FILLED, day(18)),
    ]
    assert filled(tables, "pair-1") == {BBB: 0}


# --- D2 on #195: a degenerate leg regression keeps the previous fit -----------------------
#
# Case a; MKT closes unchanged from 03-12 on in the degenerate variant, so every factor
# return of the refit of 03-20 (window 03-12..03-20) is exactly 0 and the design matrix
# has rank 1 < 2. Small residual moves up to 03-20 (|z| <= 0.55 under either fit), then
# BBB -0.006 on 03-23: open on 03-23 with the fit of 03-13. Positive control: MKT moves
# from 03-16 on, the refit of 03-20 is valid (c 0.00106, b 1.166) and the open records it.
# Without the rank check the degenerate refit is valid and the open records 03-20.

D2_RESIDUALS: Final = {
    day(16): (0.0003, 0.0),
    day(17): (-0.0002, 0.0001),
    day(18): (0.0001, -0.0002),
    day(19): (-0.0001, 0.0),
    day(20): (0.0002, 0.0001),
    day(23): (-0.006, 0.0),
}
D2_MKT: Final = {
    "degenerate": (0.0, 0.0, 0.0, 0.0, 0.0, 0.001),
    "control": (0.002, -0.003, 0.001, 0.004, -0.002, 0.001),
}


@pytest.mark.parametrize(("variant", "refit"), [("degenerate", day(13)), ("control", day(20))])
def test_a_factor_with_constant_returns_keeps_the_previous_fit(
    data_root: Path, variant: str, refit: Session
) -> None:
    steps = {
        s: Step(bbb, aaa, mkt)
        for (s, (bbb, aaa)), mkt in zip(D2_RESIDUALS.items(), D2_MKT[variant], strict=True)
    }
    snapshot_id = snapshot(data_root, Design(CASE_A, steps))
    tables = tables_of(data_root, config(snapshot_id, day(23), params()))
    assert records(tables) == [("pair-1", day(23), OPEN, PASSED)]
    parsed = reference(tables, "pair-1")
    assert parsed["refit_session"] == refit.isoformat()
    if variant == "degenerate":
        assert_model(parsed, CASE_A)


# --- #214, test 1: a hedge window shorter than the factor window -------------------------
#
# Case c, hedge lookback 5 and min_observations 3: the hedge window of the refit of 03-13 is
# 03-09..03-13, its valid levels those of 03-09, 11, 12, 13 (AAA has no bar on 03-10) with
# the factor window's origin: BBB -0.01, -0.012, -0.0135, -0.01178125; AAA -0.01, -0.008,
# -0.0065, -0.00728125. Level fit: β = -0.9078324358, mean -0.0190333249, sd 0.0004478839
# (0.31 of the BBB levels' sd). z (BBB steps -0.002, +0.0005, +0.0015): 03-13 +1.433;
# 03-16 -3.032: open long; 03-17 -1.916; 03-18 +1.433: close.
# Each wrong hedge window changes the level fit (scratch model, β / mean / sd):
# the factor window 1.259 / -0.000993 / 0.00287, no intent; the last 5 valid levels instead
# of calendar sessions 0.726 / -0.00512 / 0.00301, no intent; the factor window's first 5
# sessions 1.159 / -0.0000881 / 0.00188; levels cumulated again from the hedge window's
# start (D3 on #214) β and sd unchanged, mean +0.0000450 (+42.6 sd), open on 03-13; the
# window's first session left out (`>` instead of `>=`) fits 03-11..03-13, β -1.017.

STEPS_C: Final = {
    day(16): Step(-0.002, 0.0, 0.0005),
    day(17): Step(0.0005, 0.0, 0.002),
    day(18): Step(0.0015, 0.0, -0.001),
    day(19): Step(0.0, 0.0, 0.001),
}
FIT_C: Final = (-0.9078324357538695, -0.01903332489970037, 0.00044788390546120866)


def test_a_hedge_window_shorter_than_the_factor_window_fits_its_own_levels(
    data_root: Path,
) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_C, STEPS_C))
    strategy_params = params(hedge=hedge(lookback=5, min_observations=3))
    tables = tables_of(data_root, config(snapshot_id, day(19), strategy_params))
    assert records(tables) == [
        ("pair-1", day(16), OPEN, PASSED),
        ("pair-1", day(18), CLOSE, PASSED),
    ]
    parsed = reference(tables, "pair-1")
    assert_model(parsed, CASE_C)
    assert_fit(parsed, day(13), *FIT_C)


# --- #214, test 2: the hedge window needs hedge.min_observations valid levels ------------
#
# Case c, hedge lookback 4 and min_observations 3. The refit of 03-13 fits the levels of
# 03-11, 12, 13. MKT has no bar on 03-17 and 03-18: the hedge window of the refit of 03-20
# (03-17..03-20) holds 2 valid levels and the refit keeps the fit of 03-13, while its factor
# window holds 4 returns. Positive control: MKT has no bar on 03-17 only, 3 valid levels,
# and the open records the refit of 03-20. |z| < 2 before 03-23 under either fit; BBB -0.004
# on 03-23 opens. The factor model's count (4) or count + 1 (5) for the hedge, or `>`
# instead of `>=`, refuse the refit of 03-13 as well: no intent in either variant.

STEPS_2: Final = {
    day(16): Step(-0.001, 0.0, 0.002),
    day(17): Step(0.002, -0.0015, -0.003),
    day(18): Step(0.0015, -0.001, 0.001),
    day(19): Step(0.0, 0.001, 0.004),
    day(20): Step(-0.002, 0.002, -0.002),
    day(23): Step(-0.004, 0.0, 0.001),
}


@pytest.mark.parametrize(
    ("no_mkt_bar", "refit"),
    [((day(17), day(18)), day(13)), ((day(17),), day(20))],
)
def test_a_refit_needs_hedge_min_observations_levels_in_the_hedge_window(
    data_root: Path, no_mkt_bar: tuple[Session, ...], refit: Session
) -> None:
    missing = {s: frozenset({MKT}) for s in no_mkt_bar}
    snapshot_id = snapshot(data_root, Design(CASE_C, STEPS_2, missing=missing))
    strategy_params = params(hedge=hedge(lookback=4, min_observations=3))
    tables = tables_of(data_root, config(snapshot_id, day(23), strategy_params))
    assert records(tables) == [("pair-1", day(23), OPEN, PASSED)]
    assert reference(tables, "pair-1")["refit_session"] == refit.isoformat()


# --- #214, test 3: min_history with hedge.min_observations > factor_model's + 1 ----------
#
# Hedge lookback 7 and min_observations 6: min_history = max(4 + 1, 6) = 6. History from
# 03-09 holds 5 sessions and fails; from 03-06 the run passes the check (6 sessions; its
# window holds 5 valid levels < 6, so no fit and no intent). min_history from the factor
# model alone (5) runs from 03-09.

HEDGE_6: Final = hedge(min_observations=6)


def test_min_history_covers_hedge_min_observations(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_1))
    assert_fails_without_run_result(
        config(snapshot_id, day(19), params(hedge=HEDGE_6), history_start=day(9)),
        data_root,
        RunError,
        re.escape(
            "[history_start, period_start] = [2026-03-09, 2026-03-13] holds 5 sessions, "
            "the strategy needs min_history 6"
        ),
    )


def test_min_history_under_returns_counts_the_level_before_the_first_return(
    data_root: Path,
) -> None:
    # As above under "returns" (#413): hedge lookback 6, the bound factor_model.lookback,
    # and min_observations 5 returns need 6 valid levels, so min_history = max(4 + 1, 6) = 6;
    # a min_history from the 5 returns alone would let this history of 5 sessions run.
    returns_hedge = hedge(fit_on="returns", lookback=6, min_observations=5)
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_1))
    assert_fails_without_run_result(
        config(snapshot_id, day(19), params(hedge=returns_hedge), history_start=day(9)),
        data_root,
        RunError,
        re.escape(
            "[history_start, period_start] = [2026-03-09, 2026-03-13] holds 5 sessions, "
            "the strategy needs min_history 6"
        ),
    )


def test_a_history_of_min_history_sessions_runs(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_1))
    run_config = config(snapshot_id, day(19), params(hedge=HEDGE_6), history_start=day(6))
    assert records(tables_of(data_root, run_config)) == []


# --- #214, test 5: the factor window needs factor_model.min_observations returns ---------
#
# Case c with test 1's steps, factor_model min_observations 5, hedge lookback 5 and
# min_observations 3; the refit of 03-13 is the first (D1, D4 on #214). History from 03-06:
# the factor window 03-06..03-13 holds 4 returns (ending 03-09, 11, 12, 13), the hedge
# window 4 valid levels: no fit, no intent. Positive control from 03-05: 5 returns, the fit
# of test 1, open 03-16, close 03-18. Without the count check the window of 03-06 fits
# (β -1.107) and opens on 03-16; `>` instead of `>=`, or a count of the returns ending in
# the hedge window (3) or of its levels minus one (3), refuse the control.


@pytest.mark.parametrize(
    ("history_start", "expected"),
    [
        (day(6), []),
        (day(5), [("pair-1", day(16), OPEN, PASSED), ("pair-1", day(18), CLOSE, PASSED)]),
    ],
)
def test_a_refit_needs_factor_model_min_observations_returns_in_the_factor_window(
    data_root: Path, history_start: Session, expected: list[Any]
) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_C, STEPS_C))
    strategy_params = params(
        factor_model=factor_model(min_observations=5),
        hedge=hedge(lookback=5, min_observations=3),
    )
    run_config = config(snapshot_id, day(19), strategy_params, history_start=history_start)
    assert records(tables_of(data_root, run_config)) == expected


# --- #286: the factor model of kind "ols" -------------------------------------------------
#
# Case o: case a's constants and loadings, with residuals orthogonal to the constant and the
# MKT window returns under UNIT weights (Σe = 0, Σ MKT·e = 0, exact in fractions), solved
# from the first three: so "ols" returns the designed model and "wls" with half_life 1 does
# not. The cumulative residual returns of the factor window end at 0 at the anchor (to
# rounding). Expected values from an independent numpy computation (a fit per leg on MKT,
# cumulative residual levels, OLS level fit; a numpy script, not committed, derived from the
# one in the collapsed plan of PR #287), both kinds, level fit on the hedge window = the
# factor window. After the anchor the levels follow the FITTED model, so under "wls" they
# drift from the designed steps by (c - c') + (b - b')·MKT per session:
#   ols: β -1.276450511945393, mean 0.0010887372013651836, sd 0.0009941810219657454;
#        z 03-13 -1.0951, 03-16 -5.1185 (open long), 03-17 -4.6156, 03-18 -1.0951: no close.
#   wls: β -1.805547453950247, mean 0.001249744334663683, sd 0.0012957565197783943;
#        z 03-13 0.1828, 03-16 -2.5861 (open long), 03-17 -1.9201, 03-18 1.1372: close.
# Wrong implementations: "ols" with decay weights gives the wls column; the intercept left
# out gives a BBB loading of 1.2111.

CASE_O: Final = {
    BBB: LegModel(0.001, {MKT: 1.2}, (0.002, -0.001, 0.001, 0.004, -0.006)),
    AAA: LegModel(-0.002, {MKT: 0.8}, (-0.001, 0.002, -0.001, -0.0035, 0.0035)),
}
# The wls fit of case o with half_life 1, to the digit.
CASE_O_WLS: Final = {
    BBB: LegModel(-0.0011438537406783743, {MKT: 1.1189078662496994}, ()),
    AAA: LegModel(-0.001050036083714218, {MKT: 0.863098388260765}, ()),
}
OLS_FIT_O: Final = (-1.276450511945393, 0.0010887372013651836, 0.0009941810219657454)
WLS_FIT_O: Final = (-1.805547453950247, 0.001249744334663683, 0.0012957565197783943)
KINDS_O: Final = {
    "ols": (ols_factor_model(), CASE_O, OLS_FIT_O, [("pair-1", day(16), OPEN, PASSED)]),
    "wls": (
        factor_model(),
        CASE_O_WLS,
        WLS_FIT_O,
        [("pair-1", day(16), OPEN, PASSED), ("pair-1", day(18), CLOSE, PASSED)],
    ),
}


@pytest.mark.parametrize("kind", sorted(KINDS_O))
def test_the_fit_of_each_factor_model_kind_recovers_its_model_and_residual_levels(
    data_root: Path, kind: str
) -> None:
    group, model, (beta, mean, sd), expected = KINDS_O[kind]
    snapshot_id = snapshot(data_root, Design(CASE_O, STEPS_1))
    tables = tables_of(data_root, config(snapshot_id, day(19), params(factor_model=group)))
    assert records(tables) == expected
    parsed = reference(tables, "pair-1")
    assert_model(parsed, model)
    assert_fit(parsed, day(13), beta, mean, sd)
    assert open_weights(tables, "pair-1") == {BBB: 1.0, AAA: pytest.approx(-beta, rel=REL)}


@pytest.mark.parametrize(
    ("group", "normalized"),
    [
        (
            factor_model(),
            {
                "kind": "wls",
                "factors": ("MKT",),
                "return_type": "log",
                "lookback": 6,
                "min_observations": 4,
                "half_life": 1,
            },
        ),
        (
            ols_factor_model(),
            {
                "kind": "ols",
                "factors": ("MKT",),
                "return_type": "log",
                "lookback": 6,
                "min_observations": 4,
            },
        ),
    ],
)
def test_the_normalized_factor_model_group(
    group: dict[str, Any], normalized: dict[str, Any]
) -> None:
    # The snapshot ID is a literal: normalization does not read the snapshot.
    run_config = normalize_run_config(config("a" * 64, day(19), params(factor_model=group)))
    assert run_config.strategies[0].params["factor_model"] == normalized


# Case c under "ols" (#286), the configuration of the test above: the window of 03-06 holds
# 4 returns < 5: no fit and no intent (without the count check the "ols" fit opens on
# 03-17). The positive control from 03-05 holds 5 returns: β 0.5425930125, open 03-17
# (z-score under unit weights), no close by 03-19. The value comes from an independent
# numpy recomputation of the case (unit-weight fit, levels, OLS level fit), not from a
# script in the plan; the plan only quotes the value.


@pytest.mark.parametrize(
    ("history_start", "expected"),
    [(day(6), []), (day(5), [("pair-1", day(17), OPEN, PASSED)])],
)
def test_an_ols_refit_needs_factor_model_min_observations_returns_in_the_factor_window(
    data_root: Path, history_start: Session, expected: list[Any]
) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_C, STEPS_C))
    strategy_params = params(
        factor_model=ols_factor_model(min_observations=5),
        hedge=hedge(lookback=5, min_observations=3),
    )
    run_config = config(snapshot_id, day(19), strategy_params, history_start=history_start)
    tables = tables_of(data_root, run_config)
    assert records(tables) == expected
    if expected:
        assert reference(tables, "pair-1")["hedge_ratio"] == pytest.approx(0.5425930125, rel=REL)


# --- #215: rolling z-score statistics on levels before the factor window ----------------
#
# Case a with pre-history from 02-26 (D10 on #215); MKT has no bar on 03-03, so one return
# runs from 03-02 to 03-04. `z_score` "rolling" with lookback 10 > factor_model.lookback +
# 1 = 7 and min_observations 6. The refit of 03-13 is test 1's (case a). Its levels are
# anchored at 03-13 and run backward before the factor window with the frozen constants
# and loadings (D9, D14 on #212; D4 on #215).

PRE_HISTORY: Final = PreHistory(
    Session(date(2026, 2, 26)),
    {
        Session(date(2026, 2, 27)): Step(0.0005, -0.0067, 0.0),
        day(2): Step(-0.0048, -0.001, -0.029),
        day(3): Step(-0.0003, 0.002, -0.004),
        day(4): Step(-0.0003, 0.0025, -0.006),
        day(5): Step(0.0007, -0.0029, -0.009),
    },
)
NO_MKT_BAR_BEFORE: Final = {day(3): frozenset({MKT})}
ROLLING_10: Final = {"kind": "rolling", "lookback": 10, "min_observations": 6}

# Test 5: the open of 03-16 has the window 03-03..03-16 with 8 valid levels (03-03 and 03-10
# invalid); 03-04 lies before the factor window 03-05..03-13. z: 03-13 +0.516; 03-16 -2.320: open
# long, mean 0.0010316479, sd 0.0027354083; 03-17..03-20 -1.652, -1.341, -1.314, -1.078;
# 03-23 +0.116: close, after the refit of 03-20.
# Wrong implementations (scratch model): the window truncated at the anchor or the loadings
# re-estimated in `decide`: no intent; truncated at the factor window's start: sd
# 0.0029543 (+8 %); the intent's levels under the refit of 03-20's anchor, constants and
# loadings: close on 03-20 (z +0.027); a validity mask over the legs only: NaN levels, no
# intent; the chain filled over MKT's gap (forward fill): z -1.478 on 03-16, no intent; the
# kind ignored: no close. Re-anchoring with the intent's loadings only shifts the levels'
# origin, which leaves every z-score unchanged (D14 on #212).

STEPS_5: Final = {
    day(16): Step(-0.0078, 0.0003, -0.004),
    day(17): Step(0.0001, 0.0003, 0.002),
    day(18): Step(-0.0005, 0.0002, -0.001),
    day(19): Step(-0.0007, -0.0011, 0.0),
    day(20): Step(-0.0002, 0.0, 0.0),
    day(23): Step(0.0043, 0.0006, 0.006),
    day(24): Step(-0.0003, -0.0005, 0.002),
    day(25): Step(0.0001, -0.0002, 0.0),
}


def test_a_rolling_z_score_reaches_before_the_factor_window_with_the_frozen_model(
    data_root: Path,
) -> None:
    design = Design(CASE_A, STEPS_5, missing=NO_MKT_BAR_BEFORE, before=PRE_HISTORY)
    snapshot_id = snapshot(data_root, design)
    run_config = config(
        snapshot_id, day(25), params(z_score=ROLLING_10), history_start=PRE_HISTORY.first
    )
    tables = tables_of(data_root, run_config)
    assert records(tables) == [
        ("pair-1", day(16), OPEN, PASSED),
        ("pair-1", day(23), CLOSE, PASSED),
    ]
    parsed = reference(tables, "pair-1")
    assert_model(parsed, CASE_A)
    assert_fit(parsed, day(13), CASES["a"][2][0], 0.0010316479475765432, 0.0027354083107203756)


# `z_reversal` (#304) under the same design: the previous calendar session's z-score is
# computed from its own window, so it equals the `signal` z-score of that session wherever
# both are under one `factor_model` fit. On 03-16 z crosses the mean (03-13 +0.516, 03-16 -2.320;
# decline -2.84), so the open of the test above does not happen; from 03-17 |z| < 2 until the end.
def test_z_reversal_composes_for_residual_pairs_trading(data_root: Path) -> None:
    design = Design(CASE_A, STEPS_5, missing=NO_MKT_BAR_BEFORE, before=PRE_HISTORY)
    snapshot_id = snapshot(data_root, design)
    strategy_params = params(
        z_score=ROLLING_10,
        entry_conditions=[
            {"kind": "z_threshold", "entry_z": "2"},
            {"kind": "z_reversal", "min_decline": "0"},
        ],
    )
    run_config = config(snapshot_id, day(25), strategy_params, history_start=PRE_HISTORY.first)
    result = traced(data_root, run_config, frozenset({"signal", "z_reversal"}))
    assert records(result.tables) == []
    rows = result.trace["z_reversal"]
    signals = {r["session"]: r for r in result.trace["signal"]}
    sessions = [r["session"] for r in result.trace["signal"]]
    compared = 0
    for row in rows:
        session = row["session"]
        previous = signals.get(sessions[sessions.index(session) - 1])
        if (
            previous is None
            or previous["fit_session"] != signals[session]["fit_session"]
            or previous["z_score"] is None
        ):
            continue
        assert row["previous_z_score"] == pytest.approx(previous["z_score"], rel=REL)
        z, z_previous = row["z_score"], row["previous_z_score"]
        assert isinstance(z, float)
        assert isinstance(z_previous, float)
        side = (z > 0) - (z < 0)
        assert row["decline"] == pytest.approx(side * (z_previous - z), rel=REL, abs=1e-12)
        compared += 1
    assert compared >= 5
    # 03-16: z crossed the mean from 03-13, so the condition fails where `z_threshold` passes.
    on_16 = row_at(rows, day(16))
    assert on_16["passed"] is False
    assert isinstance(on_16["decline"], float)
    assert on_16["decline"] < 0
    assert row_at(result.trace["signal"], day(16))["side"] is None


# Test 6: the pattern of test 4 under "rolling" with test 5's pre-history and a time stop of
# 2 sessions. MKT has no bar on 03-16, 03-18 and 03-19: no entry on 03-16, open on 03-17
# (z -2.356), no z-score exit on 03-18, time stop on 03-19. Positive controls: with MKT's
# bar on 03-16 the open is on 03-16 (z -2.364); with MKT's bar on 03-18, z there is +0.075
# and the z-score exit fires. MKT forward-filled: open on 03-16 (z -2.156). The records
# equal test 4's, derived again under STEPS_6 (scratch model).

ROLLING_GAPS: Final = {
    "no MKT bar on 16, 18, 19": (
        (day(16), day(18), day(19)),
        [("pair-1", day(17), OPEN, PASSED), ("pair-1", day(19), CLOSE, PASSED)],
    ),
    "control: MKT bar on 16": (
        (day(18), day(19)),
        [("pair-1", day(16), OPEN, PASSED), ("pair-1", day(18), CLOSE, PASSED)],
    ),
    "control: MKT bar on 18": (
        (day(16), day(19)),
        [("pair-1", day(17), OPEN, PASSED), ("pair-1", day(18), CLOSE, PASSED)],
    ),
}
STEPS_6: Final = {
    day(16): Step(-0.0089, -0.0002, -0.003),
    day(17): Step(0.0007, -0.0002, 0.006),
    day(18): Step(0.0076, -0.0001, -0.004),
    day(19): Step(-0.0001, 0.0007, 0.0),
}


@pytest.mark.parametrize("variant", list(ROLLING_GAPS))
def test_a_rolling_z_score_needs_a_valid_decision_session(data_root: Path, variant: str) -> None:
    sessions, expected = ROLLING_GAPS[variant]
    missing = NO_MKT_BAR_BEFORE | {s: frozenset({MKT}) for s in sessions}
    design = Design(CASE_A, STEPS_6, missing=missing, before=PRE_HISTORY)
    snapshot_id = snapshot(data_root, design)
    strategy_params = params(z_score=ROLLING_10, exits=[time_stop(2, "none")])
    run_config = config(snapshot_id, day(19), strategy_params, history_start=PRE_HISTORY.first)
    assert records(tables_of(data_root, run_config)) == expected


# Test 7: min_history = max(factor_model.min_observations + 1, hedge.min_observations,
# z_score.min_observations) = max(5, 5, 7) = 7 (D3 on #215). History from 03-06 holds 6
# sessions and fails; from 03-05 the run passes the check (no window holds 7 valid levels,
# so no intent). Without the z_score term the history of 03-06 runs; a sum refuses 03-05.

ROLLING_7: Final = {"kind": "rolling", "lookback": 7, "min_observations": 7}


def test_min_history_covers_z_score_min_observations(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_1))
    assert_fails_without_run_result(
        config(snapshot_id, day(19), params(z_score=ROLLING_7), history_start=day(6)),
        data_root,
        RunError,
        re.escape(
            "[history_start, period_start] = [2026-03-06, 2026-03-13] holds 6 sessions, "
            "the strategy needs min_history 7"
        ),
    )


def test_a_history_of_the_z_score_min_history_runs(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_1))
    run_config = config(snapshot_id, day(19), params(z_score=ROLLING_7), history_start=day(5))
    assert records(tables_of(data_root, run_config)) == []


# --- Test 7: refusals through the run config ---------------------------------------------

FACTOR_MODEL_KEYS: Final = (
    "factor_model: parameters must be exactly ['factors', 'half_life', 'kind', 'lookback', "
    "'min_observations', 'return_type']"
)


OLS_KEYS: Final = (
    "factor_model: parameters must be exactly ['factors', 'kind', 'lookback', "
    "'min_observations', 'return_type']"
)


def without(group: dict[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in group.items() if k != key}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"factor_model": 3}, "factor_model must be a table, got 3"),
        (
            {"factor_model": factor_model(kind="pca")},
            "factor_model: kind must be one of ['wls', 'ols'], got 'pca'",
        ),
        # `return_type` is required: the return type is visible in the run config (D1 on
        # #195).
        (
            {"factor_model": without(factor_model(), "return_type")},
            f"{FACTOR_MODEL_KEYS}, got ['factors', 'half_life', 'kind', 'lookback', "
            "'min_observations']",
        ),
        (
            {"factor_model": factor_model(min_history=5)},
            f"{FACTOR_MODEL_KEYS}, got ['factors', 'half_life', 'kind', 'lookback', "
            "'min_history', 'min_observations', 'return_type']",
        ),
        (
            {"factor_model": factor_model(factors=[])},
            "factor_model: factors must be a non-empty array of instrument IDs, got ()",
        ),
        (
            {"factor_model": factor_model(factors="MKT")},
            "factor_model: factors must be a non-empty array of instrument IDs, got 'MKT'",
        ),
        (
            {"factor_model": factor_model(factors=["MKT", "BBB"])},
            "factor_model: factors must not hold any of the eligible instruments ('BBB', 'AAA'), "
            "got ('MKT', 'BBB')",
        ),
        (
            {"factor_model": factor_model(factors=["MKT", "MKT"])},
            "factor_model: factors must hold distinct instrument IDs, got ('MKT', 'MKT')",
        ),
        (
            {"factor_model": factor_model(return_type="simple")},
            "factor_model: return_type must be one of ['log'], got 'simple'",
        ),
        (
            {"factor_model": factor_model(lookback=1.5)},
            "factor_model: lookback must be an int, got 1.5",
        ),
        (
            {"factor_model": factor_model(two_factors=True, min_observations=3)},
            "factor_model: min_observations must satisfy number of factors + 3 = 5 <= "
            "min_observations <= lookback (6), got 3",
        ),
        (
            {"factor_model": factor_model(min_observations=7)},
            "factor_model: min_observations must satisfy number of factors + 3 = 4 <= "
            "min_observations <= lookback (6), got 7",
        ),
        (
            {"factor_model": factor_model(half_life=0)},
            "factor_model: half_life must be >= 1, got 0",
        ),
        (
            {"factor_model": factor_model(half_life=1.5)},
            "factor_model: half_life must be an int, got 1.5",
        ),
        # The shared groups are routed through their parser (module `pair_signal`); their
        # own rules are tested in test_pairs_trading (D6 on #213).
        ({"hedge": hedge(kind="tls")}, "hedge: kind must be one of ['ols', 'pca'], got 'tls'"),
        (
            {"z_score": {"kind": "ewma"}},
            "z_score: kind must be one of ['frozen', 'rolling', 'ewm'], got 'ewma'",
        ),
        # #214, test 4: the hedge window lies inside the factor window (D9 on #212);
        # lookback 7, the configuration of the tests on cases a and b, is the accepting
        # case (D5 on #214).
        (
            {"hedge": hedge(lookback=8)},
            "hedge: lookback must be <= factor_model.lookback + 1 (7), got 8",
        ),
        # Under "returns" the hedge window spans lookback + 1 sessions (#413).
        (
            {"hedge": hedge(fit_on="returns", lookback=7)},
            'hedge: lookback must be <= factor_model.lookback under fit_on "returns" (6), got 7',
        ),
        # #286: the kind "ols" has the keys of "wls" without `half_life`, and the same checks.
        (
            {"factor_model": ols_factor_model(half_life=1)},
            f"{OLS_KEYS}, got ['factors', 'half_life', 'kind', 'lookback', "
            "'min_observations', 'return_type']",
        ),
        (
            {"factor_model": without(ols_factor_model(), "return_type")},
            f"{OLS_KEYS}, got ['factors', 'kind', 'lookback', 'min_observations']",
        ),
        (
            {"factor_model": without(factor_model(), "half_life")},
            f"{FACTOR_MODEL_KEYS}, got ['factors', 'kind', 'lookback', 'min_observations', "
            "'return_type']",
        ),
        (
            {"factor_model": ols_factor_model(min_observations=7)},
            "factor_model: min_observations must satisfy number of factors + 3 = 4 <= "
            "min_observations <= lookback (6), got 7",
        ),
        (
            {"factor_model": ols_factor_model(factors=["MKT", "BBB"])},
            "factor_model: factors must not hold any of the eligible instruments ('BBB', 'AAA'), "
            "got ('MKT', 'BBB')",
        ),
        # Two wrong values of "wls": the message of `half_life`, as before #286.
        (
            {"factor_model": factor_model(half_life=0, return_type="simple")},
            "factor_model: half_life must be >= 1, got 0",
        ),
        # The value check of `return_type` holds under "ols" too (#286).
        (
            {"factor_model": ols_factor_model(return_type="simple")},
            "factor_model: return_type must be one of ['log'], got 'simple'",
        ),
        # #288: a refit needs two residual degrees of freedom, so number of factors + 3.
        (
            {"factor_model": factor_model(min_observations=3)},
            "factor_model: min_observations must satisfy number of factors + 3 = 4 <= "
            "min_observations <= lookback (6), got 3",
        ),
        (
            {"factor_model": factor_model(two_factors=True, min_observations=4)},
            "factor_model: min_observations must satisfy number of factors + 3 = 5 <= "
            "min_observations <= lookback (6), got 4",
        ),
        # #395: the eligibility windows are a table of exactly two tables of dates.
        ({"eligibility_windows": 3}, "eligibility_windows must be a table, got 3"),
        (
            {"eligibility_windows": {"first_sessions": {}}},
            "eligibility_windows: parameters must be exactly ['first_sessions', "
            "'last_sessions'], got ['first_sessions']",
        ),
        (
            {"eligibility_windows": {"first_sessions": {}, "last_sessions": {}, "extra": {}}},
            "eligibility_windows: parameters must be exactly ['first_sessions', "
            "'last_sessions'], got ['extra', 'first_sessions', 'last_sessions']",
        ),
        (
            {"eligibility_windows": {"first_sessions": 3, "last_sessions": {}}},
            "eligibility_windows: first_sessions must be a table, got 3",
        ),
        (
            {"eligibility_windows": windows(first={"AAA": "2026-03-06"})},
            "eligibility_windows: first_sessions: 'AAA' must be a datetime.date, got '2026-03-06'",
        ),
        (
            {"eligibility_windows": windows(last={"BBB": 20260306})},
            "eligibility_windows: last_sessions: 'BBB' must be a datetime.date, got 20260306",
        ),
        # A factor and an unknown ID are not eligible instruments.
        (
            {"eligibility_windows": windows(first={"MKT": day(6)})},
            "eligibility_windows: first_sessions: 'MKT' is not an eligible instrument "
            "(one of ['BBB', 'AAA'])",
        ),
        (
            {"eligibility_windows": windows(last={"XXX": day(6)})},
            "eligibility_windows: last_sessions: 'XXX' is not an eligible instrument "
            "(one of ['BBB', 'AAA'])",
        ),
        (
            {"eligibility_windows": windows(first={"AAA": day(10)}, last={"AAA": day(9)})},
            "eligibility_windows: 'AAA' must have first <= last session, got "
            "2026-03-10 > 2026-03-09",
        ),
    ],
)
def test_invalid_parameters_fail_before_the_run_id(
    data_root: Path, changes: dict[str, Any], message: str
) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_1))
    with pytest.raises(
        RunConfigError,
        match=f"^{re.escape(f'invalid parameters for {RESIDUAL_PAIRS_TRADING!r}: {message}')}$",
    ):
        run(config(snapshot_id, day(19), params(**changes)), data_root=data_root)
    assert run_leaves_nothing(data_root)


@pytest.mark.parametrize(
    "strategy_params",
    [
        # A group is required: no default group (test 4 of #213).
        without(params(), "z_score"),
        # A flat key of the former form beside the groups.
        params(lookback=6),
    ],
)
def test_parameters_other_than_exactly_the_keys_fail_before_the_run_id(
    data_root: Path, strategy_params: dict[str, Any]
) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_1))
    message = (
        "parameters must be exactly ['eligibility_windows', 'entry_conditions', 'exit_z', "
        "'exits', 'factor_model', 'hedge', 'pair_selection', 'sectors', 'z_score'], "
        f"got {sorted(strategy_params)}"
    )
    with pytest.raises(
        RunConfigError,
        match=f"^{re.escape(f'invalid parameters for {RESIDUAL_PAIRS_TRADING!r}: {message}')}$",
    ):
        run(config(snapshot_id, day(19), strategy_params), data_root=data_root)
    assert run_leaves_nothing(data_root)


def test_a_factor_outside_the_universe_fails_the_run(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_1))
    assert_fails_without_run_result(
        config(
            snapshot_id,
            day(19),
            params(factor_model=factor_model(factors=["MKT", "XLF"], min_observations=5)),
        ),
        data_root,
        RunError,
        re.escape("the strategy requires instruments not in the universe: XLF"),
    )


# --- Trace kinds `levels`, `fit` and `factor_fit` (#272; D1, D3 on #236) ---------------------
#
# Every run selects all four kinds. Expected values come from an independent scratch model
# (numpy, without windtunnel or this module; kept outside the repo, see the PR of #272):
# designed log returns chained into the log total-return index, the weighted fit of each refit
# window, the cumulative residual returns anchored at the window's last valid session. The
# paths are those of the tests above: case a / b with STEPS_1 (refit 03-13), STEPS_3 (refits
# 03-13 and 03-20, pair-1 held 03-16..03-24), the degenerate refit of 03-20 (D2 on #195).

TRACE_ALL: Final = frozenset({"levels", "fit", "factor_fit", "signal"})
LEVEL_FIELDS: Final = {"instrument", "log_total_return_index", "cumulative_residual_return"}
FACTOR_FIT_FIELDS: Final = {"instrument", "factor", "constant", "loading"}
# (log total-return index, cumulative residual return) of BBB and of AAA per session.
type LevelRow = tuple[tuple[float, float | None], tuple[float, float | None]]
LEVELS_A: Final[dict[Session, LevelRow]] = {
    day(13): ((4.03253125, 0.00353125), (3.50403125, -0.00196875)),
    day(16): ((4.03013125, -0.00046875), (3.50243125, -0.00196875)),
    day(17): ((4.03403125, 0.00003125), (3.50203125, -0.00196875)),
    day(18): ((4.03733125, 0.00353125), (3.49923125, -0.00196875)),
    day(19): ((4.03953125, 0.00353125), (3.49803125, -0.00196875)),
}
LEVELS_B: Final[dict[Session, LevelRow]] = {
    day(13): ((4.033875, -0.000125), (3.50525, 0.00225)),
    day(16): ((4.031675, -0.004125), (3.50353, 0.00225)),
    day(17): ((4.035075, -0.003625), (3.50343, 0.00225)),
    day(18): ((4.039375, -0.000125), (3.50003, 0.00225)),
    day(19): ((4.042075, -0.000125), (3.49853, 0.00225)),
}
# STEPS_3, refits 03-13 (case a) and 03-20 (constants and loadings in the test of the fit
# records, β, mean and sd below).
LEVELS_3: Final[dict[Session, LevelRow]] = {
    day(13): ((4.03253125, 0.00353125), (3.50403125, -0.00196875)),
    day(16): ((4.03013125, -0.00046875), (3.50243125, -0.00196875)),
    day(17): ((4.03403125, 0.00003125), (3.50203125, -0.00196875)),
    day(18): ((4.03433125, 0.00053125), (3.49923125, -0.00196875)),
    day(19): ((4.03933125, 0.00093125), (3.49993125, -0.00166875)),
    day(20): ((4.03523125, -0.0043024426366), (3.49453125, 0.0019189794024)),
    day(23): ((4.03923125, -0.0038511891559), (3.49413125, 0.0016752358861)),
    day(24): ((4.04083125, -0.00068818385635), (3.49053125, 0.0017141673264)),
    day(25): ((4.04303125, -0.00075899242093), (3.48933125, 0.0015410925492)),
}
FIT_3_AT_20: Final = (-1.7255096927911324, -0.000521151165281813, 0.0015140847486290582)


def traced_levels(data_root: Path, design: Design, end: Session, **changes: Any) -> Traced:
    snapshot_id = snapshot(data_root, design)
    two = changes.pop("two_factors", False)
    history_start = changes.pop("history_start", HISTORY_START)
    run_config = config(snapshot_id, end, params(two, **changes), history_start=history_start)
    return traced(data_root, run_config, TRACE_ALL)


def level_rows(rows: tuple[dict[str, object], ...]) -> dict[Session, list[dict[str, object]]]:
    by_session: dict[Session, list[dict[str, object]]] = {}
    for row in rows:
        session = row["session"]
        assert isinstance(session, date)
        by_session.setdefault(Session(session), []).append(row)
    return by_session


def assert_levels(
    rows: tuple[dict[str, object], ...], expected: Mapping[Session, LevelRow]
) -> None:
    """Two records per decision, first leg first, with the log total-return index and the
    cumulative residual return of each leg; `intent_id` None."""
    assert [r["session"] for r in rows] == [s for s in expected for _ in LEGS]
    for row in rows:
        assert set(row) == LEVEL_FIELDS | {"session", "intent_id"}
        assert row["intent_id"] is None
    for session, per_leg in expected.items():
        first, second = level_rows(rows)[session]
        for row, leg, (index, cumulative) in zip((first, second), LEGS, per_leg, strict=True):
            assert row["instrument"] == str(leg)
            assert row["log_total_return_index"] == pytest.approx(index, rel=REL)
            if cumulative is None:
                assert row["cumulative_residual_return"] is None
            else:
                assert row["cumulative_residual_return"] == pytest.approx(
                    cumulative, rel=REL, abs=1e-12
                )


@pytest.mark.parametrize(
    ("model", "two_factors", "expected"),
    [(CASE_A, False, LEVELS_A), (CASE_B, True, LEVELS_B)],
    ids=["case a", "case b"],
)
def test_levels_records_the_log_total_return_index_and_the_cumulative_residual_return(
    data_root: Path,
    model: Mapping[Instrument, LegModel],
    two_factors: bool,
    expected: Mapping[Session, LevelRow],
) -> None:
    traced_run = traced_levels(data_root, Design(model, STEPS_1), day(19), two_factors=two_factors)
    assert_levels(traced_run.trace["levels"], expected)


# A session on which a factor has no bar is invalid for the strategy: both legs' values are
# None although both legs have a bar. The return from 03-13 to 03-17 over the invalid 03-16
# is one observation with one constant, so the cumulative residual returns of 03-17 sit
# +0.001 (BBB) and -0.002 (AAA) above test 1's: the constant of a skipped session stays in.
# A validity mask over the legs only gives values on 03-16, 03-18 and 03-19.


def test_levels_of_a_session_without_a_factor_close_are_none_for_both_legs(
    data_root: Path,
) -> None:
    missing = {day(d): frozenset({MKT}) for d in (16, 18, 19)}
    traced_run = traced_levels(data_root, Design(CASE_A, STEPS_1, missing=missing), day(19))
    expected: dict[Session, LevelRow] = {
        day(13): LEVELS_A[day(13)],
        day(17): ((4.03403125, 0.00103125), (3.50203125, -0.00396875)),
    }
    rows = traced_run.trace["levels"]
    assert [r["session"] for r in rows] == [s for s in sorted(LEVELS_A) for _ in LEGS]
    for session in (day(16), day(18), day(19)):
        for row in level_rows(rows)[session]:
            assert row["log_total_return_index"] is None
            assert row["cumulative_residual_return"] is None
    for session, per_leg in expected.items():
        for row, (index, cumulative) in zip(level_rows(rows)[session], per_leg, strict=True):
            assert row["log_total_return_index"] == pytest.approx(index, rel=REL)
            assert row["cumulative_residual_return"] == pytest.approx(
                cumulative, rel=REL, abs=1e-12
            )


# From the refit of 03-20 the current fitted state, whose entry z-score the levels follow,
# differs from the fitted state of pair-1, held 03-16..03-24: the cumulative residual
# returns jump at 03-20 (new loadings, new anchor); the exit z-score runs on the old fit.
# Positive control of that premise: `test_the_signal_trace_kind_is_stored` (fit_session
# 03-20, intent pair-1, z_score != exit_z_score on 03-20).


@pytest.mark.parametrize(
    "z_score",
    [
        {"kind": "frozen"},
        {"kind": "rolling", "lookback": 4, "min_observations": 3},
        {"kind": "ewm", "lookback": 4, "min_observations": 3, "half_life": 2},
    ],
    ids=["frozen", "rolling", "ewm"],
)
def test_levels_follow_the_current_fit_while_an_intent_is_held(
    data_root: Path, z_score: dict[str, Any]
) -> None:
    traced_run = traced_levels(data_root, Design(CASE_A, STEPS_3), day(25), z_score=z_score)
    assert_levels(traced_run.trace["levels"], LEVELS_3)


def test_fit_and_factor_fit_have_a_record_per_refit_call_leg_and_factor(
    data_root: Path,
) -> None:
    traced_run = traced_levels(data_root, Design(CASE_A, STEPS_3), day(25))
    fits = traced_run.trace["fit"]
    assert [(r["session"], r["valid"], r["intent_id"]) for r in fits] == [
        (day(13), True, None),
        (day(20), True, None),
    ]
    beta, mean, sd = FIT_3_AT_20
    assert fits[1]["hedge_ratio"] == pytest.approx(beta, rel=REL)
    assert fits[1]["mean"] == pytest.approx(mean, rel=REL)
    assert fits[1]["standard_deviation"] == pytest.approx(sd, rel=REL)
    constants = {BBB: 0.0009928706098740478, AAA: -0.0018975939619988774}
    loadings = {BBB: 1.27793795470997, AAA: 0.8706687391654987}
    rows = traced_run.trace["factor_fit"]
    assert [(r["session"], r["instrument"], r["factor"], r["intent_id"]) for r in rows] == [
        (s, str(leg), "MKT", None) for s in (day(13), day(20)) for leg in LEGS
    ]
    for row in rows:
        assert set(row) == FACTOR_FIT_FIELDS | {"session", "intent_id"}
    for row, leg in zip(rows[2:], LEGS, strict=True):
        assert row["constant"] == pytest.approx(constants[leg], rel=REL)
        assert row["loading"] == pytest.approx(loadings[leg], rel=REL)
    for row, leg in zip(rows[:2], LEGS, strict=True):
        assert row["constant"] == pytest.approx(CASE_A[leg].constant, rel=REL)
        assert row["loading"] == pytest.approx(CASE_A[leg].loadings[MKT], rel=REL)


def test_factor_fit_has_one_record_per_leg_and_factor_with_the_legs_constant_repeated(
    data_root: Path,
) -> None:
    traced_run = traced_levels(data_root, Design(CASE_B, STEPS_1), day(19), two_factors=True)
    rows = traced_run.trace["factor_fit"]
    assert [(r["instrument"], r["factor"]) for r in rows] == [
        ("BBB", "MKT"),
        ("BBB", "SEC"),
        ("AAA", "MKT"),
        ("AAA", "SEC"),
    ]
    expected = [
        (leg, CASE_B[leg].constant, CASE_B[leg].loadings[factor])
        for leg in LEGS
        for factor in (MKT, SEC)
    ]
    for row, (_, constant, loading) in zip(rows, expected, strict=True):
        assert row["constant"] == pytest.approx(constant, rel=REL)
        assert row["loading"] == pytest.approx(loading, rel=REL)
    fit = traced_run.trace["fit"]
    assert len(fit) == 1
    assert fit[0]["hedge_ratio"] == pytest.approx(CASES["b"][2][0], rel=REL)


# History from 03-09: the refit of 03-13 holds 3 returns < min_observations, so it is invalid
# (test 5): its `fit` and `factor_fit` records hold None, and no decision before the valid
# refit of 03-20 has a cumulative residual return, while the log total-return index is
# there from 03-13. Positive control: with history from 03-05 the same days hold both
# (`test_levels_follow_the_current_fit_while_an_intent_is_held`).


def test_the_pair_kinds_carry_the_legs_of_the_configured_pair(data_root: Path) -> None:
    """Under `"fixed"`, `fit`, `signal` and the entry-condition kind carry `first_leg` and
    `second_leg` (#319), the configured pair in its order, one `signal` record per decision."""
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_3))
    run_config = config(snapshot_id, day(25), params(), history_start=day(9))
    kinds = TRACE_ALL | {"z_threshold"}
    result = traced(data_root, run_config, kinds)
    for kind in ("fit", "signal", "z_threshold"):
        rows = result.trace[kind]
        assert rows
        assert {(r["first_leg"], r["second_leg"]) for r in rows} == {("BBB", "AAA")}
    sessions = [r["session"] for r in result.trace["signal"]]
    assert len(sessions) == len(set(sessions))


def test_an_invalid_refit_records_none_and_there_is_no_cumulative_residual_return_before_a_fit(
    data_root: Path,
) -> None:
    traced_run = traced_levels(data_root, Design(CASE_A, STEPS_3), day(25), history_start=day(9))
    fits = traced_run.trace["fit"]
    assert [(r["session"], r["valid"]) for r in fits] == [(day(13), False), (day(20), True)]
    for key in ("hedge_ratio", "mean", "standard_deviation"):
        assert fits[0][key] is None
    rows = traced_run.trace["factor_fit"]
    assert [(r["session"], r["constant"] is None, r["loading"] is None) for r in rows] == [
        (day(13), True, True),
        (day(13), True, True),
        (day(20), False, False),
        (day(20), False, False),
    ]
    expected: dict[Session, LevelRow] = {
        s: ((bbb[0], None), (aaa[0], None)) if s < day(20) else (bbb, aaa)
        for s, (bbb, aaa) in LEVELS_3.items()
    }
    assert_levels(traced_run.trace["levels"], expected)


# A session without a factor close before the first valid refit (history from 03-09, MKT
# without bar on 03-16; the refit of 03-13 is invalid): both legs' values are None on 03-16;
# on the valid 03-17 the log total-return index is there (the legs' index does not depend on
# MKT's bar) and the cumulative residual return is still None. A validity taken from the
# NaN of the z-score's row would write the log index on 03-16.


def test_an_invalid_session_before_the_first_fit_has_no_values_at_all(data_root: Path) -> None:
    missing = {day(16): frozenset({MKT})}
    traced_run = traced_levels(
        data_root,
        Design(CASE_A, STEPS_3, missing=missing),
        day(19),
        history_start=day(9),
    )
    assert [(r["session"], r["valid"]) for r in traced_run.trace["fit"]] == [(day(13), False)]
    expected: dict[Session, LevelRow] = {
        s: ((bbb[0], None), (aaa[0], None)) for s, (bbb, aaa) in LEVELS_3.items() if s < day(20)
    }
    rows = traced_run.trace["levels"]
    assert [r["session"] for r in rows] == [s for s in expected for _ in LEGS]
    for row in level_rows(rows)[day(16)]:
        assert row["log_total_return_index"] is None
        assert row["cumulative_residual_return"] is None
    del expected[day(16)]
    for session, per_leg in expected.items():
        for row, (index, cumulative) in zip(level_rows(rows)[session], per_leg, strict=True):
            assert row["log_total_return_index"] == pytest.approx(index, rel=REL)
            assert row["cumulative_residual_return"] is cumulative


# The degenerate refit of 03-20 (D2 on #195; MKT constant from 03-12) is invalid and keeps
# the fit of 03-13: its records hold None, and the cumulative residual returns go on under
# the old fit and anchor. Taking the fit of the last refit call gives None from 03-20 on.

LEVELS_DEGENERATE: Final[dict[Session, float]] = {
    day(20): 0.00383125,
    day(23): -0.00216875,
}


def test_an_invalid_refit_keeps_the_previous_fit_for_the_levels(data_root: Path) -> None:
    steps = {
        s: Step(bbb, aaa, mkt)
        for (s, (bbb, aaa)), mkt in zip(D2_RESIDUALS.items(), D2_MKT["degenerate"], strict=True)
    }
    traced_run = traced_levels(data_root, Design(CASE_A, steps), day(23))
    assert [(r["session"], r["valid"]) for r in traced_run.trace["fit"]] == [
        (day(13), True),
        (day(20), False),
    ]
    assert [r["constant"] is None for r in traced_run.trace["factor_fit"]] == [
        False,
        False,
        True,
        True,
    ]
    for session, expected in LEVELS_DEGENERATE.items():
        bbb, _ = level_rows(traced_run.trace["levels"])[session]
        assert bbb["cumulative_residual_return"] == pytest.approx(expected, rel=REL, abs=1e-12)


# The third invalid path (#214, test 2): the leg regression of the refit of 03-20 succeeds,
# but the hedge window (03-17..03-20) holds 2 valid levels < min_observations 3, so the level
# fit is invalid and the refit is not adopted as a whole: `valid` False and no constant or
# loading, although the leg regressions had values.


def test_a_refit_with_too_few_levels_in_the_hedge_window_records_none(data_root: Path) -> None:
    missing = {s: frozenset({MKT}) for s in (day(17), day(18))}
    traced_run = traced_levels(
        data_root,
        Design(CASE_C, STEPS_2, missing=missing),
        day(23),
        hedge=hedge(lookback=4, min_observations=3),
    )
    assert [(r["session"], r["valid"]) for r in traced_run.trace["fit"]] == [
        (day(13), True),
        (day(20), False),
    ]
    assert [(r["session"], r["constant"], r["loading"]) for r in traced_run.trace["factor_fit"]][
        2:
    ] == [(day(20), None, None), (day(20), None, None)]


# D2 on #236, cell 12: at each open the traced model is the reference's. The `fit` and
# `factor_fit` records of its refit session equal its strategy reference, and the traced
# cumulative residual returns give the open's z-score. The last path opens on 03-23 with
# the fit of 03-20 (test of D2 on #195, control), so the refit session is looked up, not
# assumed to be the first.

OPEN_PATHS: Final = {
    "case a": (CASE_A, STEPS_1, day(19), False),
    "case b": (CASE_B, STEPS_1, day(19), True),
    "refit 03-20": (
        CASE_A,
        {
            s: Step(bbb, aaa, mkt)
            for (s, (bbb, aaa)), mkt in zip(D2_RESIDUALS.items(), D2_MKT["control"], strict=True)
        },
        day(23),
        False,
    ),
}


@pytest.mark.parametrize("name", list(OPEN_PATHS))
def test_the_traced_model_of_an_open_is_its_reference_and_gives_its_z_score(
    data_root: Path, name: str
) -> None:
    model, steps, end, two_factors = OPEN_PATHS[name]
    traced_run = traced_levels(data_root, Design(model, steps), end, two_factors=two_factors)
    (open_row,) = [r for r in traced_run.trace["signal"] if r["action"] == "open"]
    assert isinstance(open_row["intent_id"], str)
    parsed = reference(traced_run.tables, open_row["intent_id"])
    refit_session = parsed["refit_session"]
    (fit,) = [
        r for r in traced_run.trace["fit"] if r["session"] == date.fromisoformat(refit_session)
    ]
    assert fit["valid"] is True
    assert (fit["hedge_ratio"], fit["mean"], fit["standard_deviation"]) == (
        parsed["hedge_ratio"],
        parsed["mean"],
        parsed["standard_deviation"],
    )
    factors = ("MKT", "SEC") if two_factors else ("MKT",)
    for leg in ("BBB", "AAA"):
        records = [
            r
            for r in traced_run.trace["factor_fit"]
            if r["session"] == date.fromisoformat(refit_session) and r["instrument"] == leg
        ]
        assert [r["factor"] for r in records] == list(factors)
        assert {r["constant"] for r in records} == {parsed["legs"][leg]["constant"]}
        assert {r["factor"]: r["loading"] for r in records} == parsed["legs"][leg]["loadings"]
    open_session = open_row["session"]
    assert isinstance(open_session, date)
    first, second = level_rows(traced_run.trace["levels"])[Session(open_session)]
    spread = (
        first["cumulative_residual_return"]
        - parsed["hedge_ratio"] * (second["cumulative_residual_return"])
    )
    z = (spread - parsed["mean"]) / parsed["standard_deviation"]
    assert open_row["z_score"] == pytest.approx(z, rel=REL)


# --- #296: the refit session of a fit is the session of the refit, not the anchor's -------
#
# Case c with test 1's steps of #214 (STEPS_2), hedge lookback 4 and min_observations 3, and
# AAA without a bar on 03-20, a refit session (end of the ISO week). The refit of 03-20 is
# adopted: its anchor, the last valid session of the factor window, is 03-19. pair-1 opens on
# 03-19 under the fit of 03-13 and the decision of 03-20 closes it; pair-2 opens on 03-23
# under the fit of 03-20, whose refit session is 03-20, not the anchor 03-19. A fit built
# with the anchor session records 03-19 in `fit_session` and in the strategy reference.


def test_the_refit_session_of_an_adopted_refit_is_its_session_when_a_leg_has_no_bar_there(
    data_root: Path,
) -> None:
    missing = {day(20): frozenset({AAA})}
    snapshot_id = snapshot(data_root, Design(CASE_C, STEPS_2, missing=missing))
    strategy_params = params(hedge=hedge(lookback=4, min_observations=3))
    traced_run = traced(
        data_root, config(snapshot_id, day(23), strategy_params), frozenset({"signal"})
    )
    assert records(traced_run.tables) == [
        ("pair-1", day(19), OPEN, PASSED),
        ("pair-1", day(20), CLOSE, PASSED),
        ("pair-2", day(23), OPEN, PASSED),
    ]
    assert row_at(traced_run.trace["signal"], day(23))["fit_session"] == day(20)
    assert reference(traced_run.tables, "pair-2")["refit_session"] == day(20).isoformat()


# --- #297: the cost filter of ResidualPairsTrading ---------------------------------------
#
# Case a (test 1) with a cost config and a `cost_filter` that passes (ratio 0.000001): a
# cross-check of the composition for the second strategy, not a hand derivation. At the
# open's decision the record is that of the current `hedge` fit; the gain is
# gross * |s - mean| / (1 + |beta|) = gross * |z| * sd / (1 + |beta|), with gross the sum of
# |order quantity| * close at the decision, from the run's own orders and snapshot; the cost
# is `round_trip_cost` at those quantities and closes, held 10 days.


def test_the_cost_filter_composes_for_residual_pairs_trading(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, Design(CASE_A, STEPS_1))
    conditions = [
        {"kind": "z_threshold", "entry_z": "2"},
        {"kind": "cost_filter", "min_gain_cost_ratio": "0.000001", "expected_holding_days": 10},
    ]
    commission = ComponentConfig(
        "windtunnel.components.commission:IbkrFixed",
        {
            "per_share": "0.005",
            "min_per_order": "1.00",
            "max_pct_of_trade_value": "0.01",
            "sec_fee_rate_on_sale_value": "0.0000278",
            "taf_rate_per_share_sold": "0.000166",
            "taf_max_per_trade": "8.30",
            "cat_rate_per_share": "0.000035",
        },
    )
    slippage = ComponentConfig("windtunnel.components.slippage:FixedBpsSlippage", {"bps": "2"})
    borrow = ComponentConfig(
        "windtunnel.components.borrow:FlatBorrow",
        {"borrow_rate_annual": "0.032", "day_count": "ACT/360"},
    )
    run_config = replace(
        config(snapshot_id, day(19), params(entry_conditions=conditions)),
        commission=commission,
        slippage=slippage,
        borrow=borrow,
    )
    result = traced(data_root, run_config, frozenset({"signal", "cost_filter"}))

    (open_row,) = [r for r in result.trace["signal"] if r["action"] == "open"]
    session = open_row["session"]
    assert isinstance(session, date)
    cost = row_at(result.trace["cost_filter"], Session(session))
    parsed = reference(result.tables, "pair-1")
    assert cost["fit_id"] == f"hedge-{parsed['refit_session']}"
    assert cost["passed"] is True

    orders = [o for o in result.tables.orders if o.decision_session == session]
    assert len(orders) == 2
    snap = read_snapshot(data_root / "snapshots", snapshot_id)
    closes = {
        (r["instrument"], r["session"]): price_from_float(r["close"])
        for r in snap.bars.to_pylist()
        if r["session"] == session
    }
    prices = {o.instrument: closes[(str(o.instrument), session)] for o in orders}
    quantities = {o.instrument: o.quantity for o in orders}
    gross = sum(abs(q) * prices[i] for i, q in quantities.items())
    assert isinstance(open_row["z_score"], float)
    assert isinstance(open_row["standard_deviation"], float)
    gain = (
        float(gross)
        * abs(open_row["z_score"])
        * open_row["standard_deviation"]
        / (1 + abs(parsed["hedge_ratio"]))
    )
    assert cost["expected_gain"] == pytest.approx(gain, rel=REL)
    expected = round_trip_cost(
        IbkrFixed(commission.params),
        FixedBpsSlippage(slippage.params),
        FlatBorrow(borrow.params),
        [RoundTripLeg(q, prices[i], prices[i]) for i, q in quantities.items()],
        10,
    )
    assert cost["expected_cost"] == float(expected.total)


# --- #395: eligibility windows ------------------------------------------------------------
#
# Case a with the fixed pair (BBB, AAA); the refit of 03-13 takes the sessions 03-05..03-13
# (the factor window, 7 sessions), so an instrument whose window starts after 03-05 does not
# take part in it. Values of test 1 (case a): z 03-16 -3.58675195485636, 03-17
# -3.112170604515406, 03-18 +0.2098988478712685; the refit of 03-20 (STEPS_3) has β
# -1.7255096927911324, mean -0.000521151165281813, sd 0.0015140847486290582.

WINDOW_KINDS: Final = frozenset({"fit", "factor_fit", "levels", "signal"})
Z_16: Final = -3.58675195485636
Z_17: Final = -3.112170604515406


def rows_at(
    rows: tuple[dict[str, object], ...], session: Session, **fields: object
) -> list[dict[str, object]]:
    """The rows of a trace kind at `session` whose `fields` match."""
    return [
        r for r in rows if r["session"] == session and all(r[k] == v for k, v in fields.items())
    ]


def traced_windows(
    data_root: Path,
    design: Design,
    period_end: Session,
    eligibility_windows: dict[str, Any],
    **changes: Any,
) -> Traced:
    snapshot_id = snapshot(data_root, design)
    strategy_params = params(eligibility_windows=eligibility_windows, **changes)
    return traced(data_root, config(snapshot_id, period_end, strategy_params), WINDOW_KINDS)


def test_the_normalized_windows_are_sorted_by_id_and_belong_to_the_run_config_id() -> None:
    first = {"BBB": day(6), "AAA": day(5)}
    ordered = config("a" * 64, day(19), params(eligibility_windows=windows(first=first)))
    reversed_ = config(
        "a" * 64, day(19), params(eligibility_windows=windows(first=dict(reversed(first.items()))))
    )
    other = config(
        "a" * 64,
        day(19),
        params(eligibility_windows=windows(first={"BBB": day(6), "AAA": day(9)})),
    )
    with_last = config(
        "a" * 64,
        day(19),
        params(eligibility_windows=windows(first=first, last={"BBB": day(17), "AAA": day(18)})),
    )
    normalized = normalize_run_config(with_last).strategies[0].params["eligibility_windows"]
    assert normalized == {
        "first_sessions": {"AAA": day(5), "BBB": day(6)},
        "last_sessions": {"AAA": day(18), "BBB": day(17)},
    }
    assert isinstance(normalized, Mapping)
    for table in normalized.values():
        assert isinstance(table, Mapping)
        assert list(table) == sorted(table)
    assert run_config_id(ordered) == run_config_id(reversed_)
    assert run_config_id(ordered) != run_config_id(other)
    assert run_config_id(ordered) != run_config_id(with_last)


# --- Joining: the window covers the factor window ----------------------------------------


def test_an_instrument_whose_window_starts_at_the_factor_window_start_takes_part(
    data_root: Path,
) -> None:
    result = traced_windows(
        data_root, Design(CASE_A, STEPS_1), day(19), windows(first={"AAA": day(5)})
    )
    assert records(result.tables) == [
        ("pair-1", day(16), OPEN, PASSED),
        ("pair-1", day(18), CLOSE, PASSED),
    ]


def test_an_instrument_whose_window_starts_inside_the_factor_window_joins_a_later_refit(
    data_root: Path,
) -> None:
    result = traced_windows(
        data_root, Design(CASE_A, STEPS_3), day(25), windows(first={"AAA": day(6)})
    )
    assert records(result.tables) == []
    # The refit of 03-13 (window from 03-05): AAA takes no part, so the fixed pair has no
    # level fit, and nothing is fitted for BBB either.
    (fit,) = rows_at(result.trace["fit"], day(13))
    assert (fit["valid"], fit["hedge_ratio"], fit["mean"], fit["standard_deviation"]) == (
        False,
        None,
        None,
        None,
    )
    factor_fits = rows_at(result.trace["factor_fit"], day(13))
    assert [(r["instrument"], r["constant"], r["loading"]) for r in factor_fits] == [
        ("BBB", None, None),
        ("AAA", None, None),
    ]
    # The refit of 03-20 (window from 03-12) holds the whole window of both legs.
    (fit,) = rows_at(result.trace["fit"], day(20))
    assert fit["valid"] is True
    assert (fit["hedge_ratio"], fit["mean"], fit["standard_deviation"]) == pytest.approx(
        FIT_3_AT_20, rel=REL
    )
    assert all(r["constant"] is not None for r in rows_at(result.trace["factor_fit"], day(20)))


# --- The last session closes the intents on the instrument -------------------------------


def last_session(instrument: str, session: Session) -> dict[str, Any]:
    return windows(last={instrument: session})


def test_the_close_at_the_last_session_of_a_leg_states_end_of_eligibility(
    data_root: Path,
) -> None:
    result = traced_windows(
        data_root, Design(CASE_A, STEPS_1), day(19), last_session("AAA", day(17))
    )
    assert closes(result.tables) == [("pair-1", day(17), "end_of_eligibility")]
    # The decision of 03-17 closes an intent that is not being unwound: `blocked` follows the
    # precedence unwind, active_intent (the entry rule fires), and the exit z-score is the
    # intent's.
    (signal,) = rows_at(result.trace["signal"], day(17))
    assert signal["z_score"] == pytest.approx(Z_17, rel=REL)
    assert (signal["side"], signal["blocked"], signal["action"]) == (
        "long",
        "active_intent",
        "close",
    )
    assert signal["exit_z_score"] == pytest.approx(Z_17, rel=REL)
    # After its last session the leg has no level, the other leg keeps its own.
    expected = {day(18): 4.03733125, day(19): 4.03953125}
    for session, log_index in expected.items():
        (bbb,) = rows_at(result.trace["levels"], session, instrument="BBB")
        (aaa,) = rows_at(result.trace["levels"], session, instrument="AAA")
        assert bbb["log_total_return_index"] == pytest.approx(log_index, rel=REL)
        assert bbb["cumulative_residual_return"] == pytest.approx(0.00353125, rel=REL)
        assert (aaa["log_total_return_index"], aaa["cumulative_residual_return"]) == (None, None)


def test_the_last_session_of_the_second_leg_closes_the_intent_too(data_root: Path) -> None:
    result = traced_windows(
        data_root, Design(CASE_A, STEPS_1), day(19), last_session("BBB", day(17))
    )
    assert closes(result.tables) == [("pair-1", day(17), "end_of_eligibility")]


def test_the_end_of_eligibility_ranks_above_the_z_score_exit(data_root: Path) -> None:
    result = traced_windows(
        data_root, Design(CASE_A, STEPS_1), day(19), last_session("AAA", day(18))
    )
    assert closes(result.tables) == [("pair-1", day(18), "end_of_eligibility")]


def test_no_open_at_the_last_session_of_a_leg(data_root: Path) -> None:
    # The entry rule fires on 03-16 (z -3.587), the leg's last session: no open, and the
    # `signal` record says why.
    result = traced_windows(
        data_root, Design(CASE_A, STEPS_1), day(19), last_session("AAA", day(16))
    )
    assert records(result.tables) == []
    (signal,) = rows_at(result.trace["signal"], day(16))
    assert signal["z_score"] == pytest.approx(Z_16, rel=REL)
    assert (signal["side"], signal["blocked"], signal["action"]) == (
        "long",
        "end_of_eligibility",
        "none",
    )
    # The session after has no z-score: the leg's data after its window is masked.
    (after,) = rows_at(result.trace["signal"], day(17))
    assert after["z_score"] is None


def test_a_last_session_after_the_exit_changes_nothing(data_root: Path) -> None:
    result = traced_windows(
        data_root, Design(CASE_A, STEPS_1), day(19), last_session("AAA", day(19))
    )
    assert records(result.tables) == [
        ("pair-1", day(16), OPEN, PASSED),
        ("pair-1", day(18), CLOSE, PASSED),
    ]
    assert closes(result.tables) == [("pair-1", day(18), "z_score_exit")]


def test_a_last_session_that_is_not_a_session_closes_at_the_first_session_after_it(
    data_root: Path,
) -> None:
    # Saturday 03-21, inside the holding period 03-16..03-24 of STEPS_3.
    result = traced_windows(
        data_root,
        Design(CASE_A, STEPS_3),
        day(25),
        last_session("AAA", day(21)),
    )
    assert closes(result.tables) == [("pair-1", day(23), "end_of_eligibility")]
    # The refit of 03-20 is at or before the last session: both legs take part.
    (fit,) = rows_at(result.trace["fit"], day(20))
    assert fit["valid"] is True
    assert (fit["hedge_ratio"], fit["mean"], fit["standard_deviation"]) == pytest.approx(
        FIT_3_AT_20, rel=REL
    )


def test_an_intent_with_an_expired_open_leg_closes_with_end_of_eligibility(
    data_root: Path,
) -> None:
    # Test 6's design: AAA's allocation of the open of 03-16 expires, the intent is being
    # unwound at the decision of 03-17, AAA's last session. Its first close states
    # `end_of_eligibility` (D1.4); without the window the same decision states `unwind`.
    design = Design(CASE_A, STEPS_1, null_open=(AAA, day(17)))
    control = traced_windows(data_root, design, day(18), windows())
    assert closes(control.tables) == [("pair-1", day(17), "unwind")]
    result = traced_windows(data_root, design, day(18), last_session("AAA", day(17)))
    assert closes(result.tables) == [("pair-1", day(17), "end_of_eligibility")]
    # `blocked` and `exit_z_score` are those of the unwind (the same decision without a window).
    (signal,) = rows_at(result.trace["signal"], day(17))
    (control_signal,) = rows_at(control.trace["signal"], day(17))
    assert signal["z_score"] == pytest.approx(Z_17, rel=REL)
    assert (signal["side"], signal["blocked"], signal["exit_z_score"], signal["action"]) == (
        "long",
        "unwind",
        None,
        "close",
    )
    assert signal == control_signal


def test_a_close_sent_again_at_the_last_session_states_unwind(data_root: Path) -> None:
    # The z-score exit of 03-18 fills BBB at the open of 03-19, AAA's leg expires (null open):
    # the intent is still active with its close sent, and 03-19, AAA's last session, resends it.
    design = Design(CASE_A, STEPS_1, null_open=(AAA, day(19)))
    control = traced_windows(data_root, design, day(19), windows())
    expected = [("pair-1", day(18), "z_score_exit"), ("pair-1", day(19), "unwind")]
    assert closes(control.tables) == expected
    result = traced_windows(data_root, design, day(19), last_session("AAA", day(19)))
    assert closes(result.tables) == expected


def test_a_window_beyond_the_data_has_no_effect(data_root: Path) -> None:
    # BBB's first session is before the history start, AAA's last session after the period
    # end, a session that is not in the snapshot: nothing differs from the run without windows.
    design = Design(CASE_A, STEPS_3)
    plain = traced_windows(data_root, design, day(25), windows())
    beyond = traced_windows(
        data_root,
        design,
        day(25),
        windows(first={"BBB": date(2026, 3, 2)}, last={"AAA": date(2026, 3, 28)}),
    )
    assert records(beyond.tables) == records(plain.tables) != []
    assert beyond.trace == plain.trace
