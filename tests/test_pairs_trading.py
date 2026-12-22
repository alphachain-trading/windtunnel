"""Pairs trading through Run, on hand-built synthetic snapshots (#161; ADR 0007).

The pair is (BBB, AAA): BBB is the first leg (weight 1), AAA the second, so a strategy
that sorts the IDs trades the inverse pair. Every close is exp of a log value chosen by
hand, written below as y = log close of BBB and x = log close of AAA; open = close, so a
fill takes the session's own value. Refits run on the last session of each ISO week
(Fridays); `z_score` is "frozen", `entry_z` 2 (of its `z_threshold`) and `exit_z` 0.5 unless a
scenario says otherwise. Each expected hedge ratio β, mean, standard deviation (sd, ddof 1)
and z-score is derived in the comments; each wrong implementation named there changes the audit
trail. The strategy works on the log total-return index, which equals the log close in a
path without dividends.

The rolling and exponentially weighted z-score statistics (#215) have their own scenario;
their expected values come from an independent scratch model (numpy and pandas, without
windtunnel; the scratch script is in the PR of #215), which also shows each wrong
implementation named in the comments changing at least one expectation.

A RuntimeWarning is an error in this module, so a log of a close <= 0 or a division by a
zero variance fails the run; `test_a_runtime_warning_is_an_error_in_this_module` is the
positive control.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any, Final

import numpy as np
import pytest

from tests.cost_configs import ZERO_BORROW, ZERO_COMMISSION, ZERO_SLIPPAGE
from tests.synthetic_snapshots import build_snapshot
from tests.test_run_preconditions import assert_fails_without_run_result
from tests.test_walking_skeleton import run_leaves_nothing
from windtunnel.components.borrow.flat_borrow import FlatBorrow
from windtunnel.components.commission.ibkr_fixed import IbkrFixed
from windtunnel.components.slippage.fixed_bps import FixedBpsSlippage
from windtunnel.cost_model import RoundTripLeg, round_trip_cost
from windtunnel.decision_pipeline import COST_ESTIMATE_INTENT_ID, Target
from windtunnel.kernel import (
    AllocationOutcome,
    AuditRecordRow,
    ComponentConfig,
    CostKind,
    ExpiryReason,
    FateKind,
    FillConvention,
    InitialCapital,
    Instrument,
    Lifecycle,
    PriceField,
    RefitSchedule,
    ResultTables,
    RunConfig,
    RunConfigError,
    Session,
    StrategyEntry,
)
from windtunnel.persistence import read_run_result, read_trace
from windtunnel.run import RunError, run
from windtunnel.snapshot import Bar, Dividend
from windtunnel.strategy_interface import Leg, OpenIntent

pytestmark = pytest.mark.filterwarnings("error::RuntimeWarning")

PAIRS_TRADING: Final = "windtunnel.components.strategy:PairsTrading"
STRATEGY_ID: Final = "pairs"
AAA, BBB = Instrument("AAA"), Instrument("BBB")
PASS_THROUGH: Final = ComponentConfig("windtunnel.components.risk_manager:PassThrough", {})
SCRIPTED_RM: Final = "tests.components.scripted_risk_manager:ScriptedRiskManager"
# Float expectations: the log/exp round trip and the summations leave a relative error
# of about 1e-15, which the division by a standard deviation amplifies by about 100.
REL: Final = 1e-9

OPEN, CLOSE = Lifecycle.OPEN, Lifecycle.CLOSE
PASSED, VETOED = FateKind.PASSED, FateKind.VETOED


def day(d: int) -> Session:
    return Session(date(2026, 3, d))


# An invalid close of one leg on one session, by kind (D2 on #161).
INVALID: Final = "invalid"
INVALID_KINDS: Final = ("missing bar", "null close")


@dataclass(frozen=True, slots=True)
class NullOpen:
    """A bar with a null open and the log close `log_close`: an order expires at a (1, open)
    fill slot there while the session's close stays valid (D4 on #162)."""

    log_close: str


# A log close as a decimal string, INVALID, a literal close, or a bar with a null open.
type Cell = str | float | NullOpen


@dataclass(frozen=True, slots=True)
class Day:
    """One session of a hand-built path: the first leg's (BBB) and the second leg's (AAA)
    log close as decimal strings, INVALID, a literal close as a float, or a NullOpen."""

    session: Session
    first: Cell
    second: Cell


def bar(instrument: Instrument, session: Session, cell: Cell, kind: str) -> Bar | None:
    if cell == INVALID:
        if kind == "missing bar":
            return None
        return Bar(instrument, session, 10.0, 10.0, 10.0, None, 1000.0)
    if isinstance(cell, NullOpen):
        price = math.exp(float(cell.log_close))
        return Bar(instrument, session, None, price, price, price, 1000.0)
    price = cell if isinstance(cell, float) else math.exp(float(cell))
    return Bar(instrument, session, price, price, price, price, 1000.0)


def snapshot(
    data_root: Path,
    path: tuple[Day, ...],
    kind: str = "missing bar",
    dividends: tuple[Dividend, ...] = (),
) -> str:
    bars = [
        b
        for d in path
        for instrument, cell in ((BBB, d.first), (AAA, d.second))
        if (b := bar(instrument, d.session, cell, kind)) is not None
    ]
    sessions = tuple(d.session for d in path)
    return build_snapshot(data_root / "snapshots", sessions, bars, dividends)


def hedge(**changes: Any) -> dict[str, Any]:
    return {"kind": "ols", "fit_on": "levels", "lookback": 4, "min_observations": 3} | changes


def rolling(**changes: Any) -> dict[str, Any]:
    """A `z_score` group of kind "rolling"."""
    return {"kind": "rolling", "lookback": 8, "min_observations": 6} | changes


def ewm(**changes: Any) -> dict[str, Any]:
    """A `z_score` group of kind "ewm"; a change to None drops the key."""
    group = {"kind": "ewm", "lookback": 8, "min_observations": 6, "half_life": 4} | changes
    return {k: v for k, v in group.items() if v is not None}


def params(entry_z: str | None = None, **changes: Any) -> dict[str, Any]:
    """The strategy parameters; `entry_z` replaces the threshold of the one `z_threshold`."""
    base: dict[str, Any] = {
        "pair": ["BBB", "AAA"],
        "hedge": hedge(),
        "z_score": {"kind": "frozen"},
        "entry_conditions": [{"kind": "z_threshold", "entry_z": "2"}],
        "exit_z": "0.5",
        "exits": [],
    }
    if entry_z is not None:
        base["entry_conditions"] = [{"kind": "z_threshold", "entry_z": entry_z}]
    return base | changes


def config(
    snapshot_id: str,
    history_start: Session,
    period_start: Session,
    period_end: Session,
    strategy_params: dict[str, Any],
    risk_manager: ComponentConfig = PASS_THROUGH,
) -> RunConfig:
    return RunConfig(
        config_schema_version=1,
        snapshot_id=snapshot_id,
        instruments=(AAA, BBB),
        history_start=history_start,
        period_start=period_start,
        period_end=period_end,
        fill_convention=FillConvention(1, PriceField.OPEN),
        backend="native",
        initial_capital=InitialCapital(Decimal("100000.00"), "USD"),
        strategies=(
            StrategyEntry(
                id=STRATEGY_ID,
                component=PAIRS_TRADING,
                refit_schedule=RefitSchedule.LAST_SESSION_OF_ISO_WEEK,
                params=strategy_params,
            ),
        ),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction:EqualSize",
            {"gross_notional": "10000"},
        ),
        risk_manager=risk_manager,
        commission=ZERO_COMMISSION,
        borrow=ZERO_BORROW,
        slippage=ZERO_SLIPPAGE,
    )


def tables_of(data_root: Path, run_config: RunConfig) -> ResultTables:
    return read_run_result(run(run_config, data_root=data_root).run_dir).tables


def records(tables: ResultTables) -> list[tuple[str, Session, Lifecycle, FateKind]]:
    return [(r.intent_id, r.session, r.lifecycle, r.fate) for r in tables.audit_records]


def closes(tables: ResultTables) -> list[tuple[str, Session, str | None]]:
    """The `close` rows with their exit reasons (#224)."""
    return [
        (r.intent_id, r.session, r.exit_reason)
        for r in tables.audit_records
        if r.lifecycle == CLOSE
    ]


def open_record(tables: ResultTables, intent_id: str) -> AuditRecordRow:
    (row,) = [r for r in tables.audit_records if r.intent_id == intent_id and r.lifecycle == OPEN]
    return row


def open_weights(tables: ResultTables, intent_id: str) -> dict[Instrument, float | None]:
    row = open_record(tables, intent_id)
    return {
        leg.instrument: leg.weight
        for leg in tables.audit_legs
        if leg.intent_id == intent_id and leg.session == row.session
    }


type AllocationFact = tuple[Session, Instrument, AllocationOutcome, Session | None]


def allocations(tables: ResultTables, intent_id: str) -> list[AllocationFact]:
    """The intent's allocations as (decision session, instrument, outcome, fill session),
    sorted; every expiry here is for a missing price."""
    rows = [a for a in tables.allocations if a.intent_id == intent_id]
    assert all(
        a.expiry_reason is ExpiryReason.MISSING_PRICE
        for a in rows
        if a.outcome is AllocationOutcome.EXPIRED
    )
    return sorted((a.session, a.instrument, a.outcome, a.fill_session) for a in rows)


def filled(tables: ResultTables, intent_id: str) -> dict[Instrument, int]:
    """The intent's filled quantity per leg, summed over its filled allocations."""
    quantities: dict[Instrument, int] = {}
    for a in tables.allocations:
        if a.intent_id == intent_id and a.outcome is AllocationOutcome.FILLED:
            quantities[a.instrument] = quantities.get(a.instrument, 0) + a.quantity
    return quantities


def reference(tables: ResultTables, intent_id: str) -> dict[str, Any]:
    """The open's strategy reference, parsed; its layout is the canonical one (D6)."""
    text = open_record(tables, intent_id).strategy_reference
    assert text is not None
    parsed: dict[str, Any] = json.loads(text)
    assert text == json.dumps(parsed, sort_keys=True, separators=(",", ":"))
    assert set(parsed) == {"hedge_ratio", "mean", "refit_session", "standard_deviation"}
    return parsed


def assert_fit(
    parsed: dict[str, Any], refit_session: Session, beta: float, mean: float, sd: float
) -> None:
    assert parsed["refit_session"] == refit_session.isoformat()
    assert parsed["hedge_ratio"] == pytest.approx(beta, rel=REL)
    assert parsed["mean"] == pytest.approx(mean, rel=REL)
    assert parsed["standard_deviation"] == pytest.approx(sd, rel=REL)


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


def test_a_runtime_warning_is_an_error_in_this_module() -> None:
    # Positive control of the "no RuntimeWarning" assertions below.
    with pytest.raises(RuntimeWarning):
        np.log(np.zeros(1))


# --- Scenario A: entry, exit, refit between them (tests 1, 2, 3, 5; D6, D8 on #18) ----
#
# Hedge lookback 4, min_observations 3; history 03-02, period 03-05 to 03-16.
# Refit 03-06 over 03-03..03-06: x = [3.0, 3.2, 3.1, 3.3], y = [2.51, 2.61, 2.53, 2.65];
#   x̄ = 3.15, Sxx = 0.05, Sxy = 0.025, so β = 0.5; s = y - 0.5x = [1.01, 1.01, 0.98, 1.00],
#   mean 1.0, sum of squares 0.0006, sd = sqrt(0.0002) = 0.0141421 (ddof 0: 0.0122474).
#   Other estimators: no intercept β 0.817, inverted regression 1.908, OLS on log returns
#   0.633; none of them opens in this path.
# z = (y - 0.5x - 1) / 0.0141421 under that fit:
#   03-06 0; 03-09 -1.838 (ddof 0: -2.123, which would open here); 03-10 -2.404: open
#   long, legs BBB +1, AAA -0.5 (a z-score on the previous session's closes opens on
#   03-11; a refit on every decision gives β 0.6 on 03-09 and 0.624 on 03-10 and never
#   opens); 03-11 -1.414 (an exit against entry_z closes here); 03-12 -0.707;
#   03-13 -0.990; 03-16 -0.297: close.
# Refit 03-13 over 03-10..03-13 changes the fit: β' = 0.45, mean' 1.133,
#   sd' = sqrt(103/1500000) = 0.0082865; its z on 03-13 is +0.362, so an exit with the
#   latest fit instead of the entry's closes on 03-13, and its z on 03-16 is +2.75, so an
#   open in the same decision as the close would add a short open.

PATH_A: Final = (
    Day(day(2), "2.625", "3.25"),
    Day(day(3), "2.51", "3.0"),
    Day(day(4), "2.61", "3.2"),
    Day(day(5), "2.53", "3.1"),
    Day(day(6), "2.65", "3.3"),
    Day(day(9), "2.574", "3.2"),
    Day(day(10), "2.516", "3.1"),
    Day(day(11), "2.58", "3.2"),
    Day(day(12), "2.44", "2.9"),
    Day(day(13), "2.486", "3.0"),
    Day(day(16), "2.5958", "3.2"),
)


@pytest.fixture(scope="module")
def tables_a(tmp_path_factory: pytest.TempPathFactory) -> ResultTables:
    data_root = tmp_path_factory.mktemp("a") / "data"
    snapshot_id = snapshot(data_root, PATH_A)
    return tables_of(data_root, config(snapshot_id, day(2), day(5), day(16), params()))


def test_entry_and_exit_sessions(tables_a: ResultTables) -> None:
    assert records(tables_a) == [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(16), CLOSE, PASSED),
    ]
    assert closes(tables_a) == [("pair-1", day(16), "z_score_exit")]


def test_the_open_weights_the_legs_1_and_minus_the_hedge_ratio(tables_a: ResultTables) -> None:
    weights = open_weights(tables_a, "pair-1")
    assert weights == {BBB: 1.0, AAA: pytest.approx(-0.5, rel=REL)}


def test_the_strategy_reference_records_the_fit_of_the_entry(tables_a: ResultTables) -> None:
    assert_fit(reference(tables_a, "pair-1"), day(6), 0.5, 1.0, math.sqrt(0.0002))


# --- D4 on #161: a vetoed open leaves no active intent (D10 on #161) --------------------
#
# Path A with y = 2.57 on 03-11: z = (2.57 - 1.6 - 1) / 0.0141421 = -2.121, beyond
# -entry_z on 03-10 and 03-11. The rest of path A is unchanged, so pair-1 closes on 03-16.

PATH_A_TWICE: Final = tuple(
    Day(d.session, "2.57", d.second) if d.session == day(11) else d for d in PATH_A
)


def test_without_a_veto_an_active_intent_blocks_a_second_open(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, PATH_A_TWICE)
    tables = tables_of(data_root, config(snapshot_id, day(2), day(5), day(16), params()))
    assert records(tables) == [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(16), CLOSE, PASSED),
    ]


def test_after_a_vetoed_open_the_next_decision_opens_a_new_intent(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, PATH_A_TWICE)
    veto = ComponentConfig(
        SCRIPTED_RM,
        {
            "schedule": (
                {
                    "session": day(10),
                    "strategy_id": STRATEGY_ID,
                    "intent_id": "pair-1",
                    "fate": "vetoed",
                    "reason": "test veto",
                },
            )
        },
    )
    tables = tables_of(
        data_root, config(snapshot_id, day(2), day(5), day(16), params(), risk_manager=veto)
    )
    assert records(tables) == [
        ("pair-1", day(10), OPEN, VETOED),
        ("pair-2", day(11), OPEN, PASSED),
        ("pair-2", day(16), CLOSE, PASSED),
    ]
    assert open_weights(tables, "pair-2") == {BBB: 1.0, AAA: pytest.approx(-0.5, rel=REL)}
    assert_fit(reference(tables, "pair-2"), day(6), 0.5, 1.0, math.sqrt(0.0002))


# --- Scenario E: unwind on a one-sided fill (#162; D9 on #18; D1-D4 on #162) ------------
#
# Path A and its fit of 03-06 (β 0.5, mean 1, sd sqrt(0.0002)); pair-1 opens long on
# 03-10 and fills at the open of 03-11 under fill convention (1, open). An intent is
# closed when its last record is a close and every leg's filled allocations sum to 0.
# A missing bar at a fill slot is also the bar of the next decision session, so the
# unwind close there goes out without a valid close (D1 on #162); a null open lets the
# order expire while the session's close stays valid (D4 on #162).

FILLED, EXPIRED = AllocationOutcome.FILLED, AllocationOutcome.EXPIRED


def with_days(*days: Day) -> tuple[Day, ...]:
    """Path A with the given sessions replaced."""
    by_session = {d.session: d for d in days}
    return tuple(by_session.get(d.session, d) for d in PATH_A)


# Test 1: AAA's bar is missing on 03-11, the fill slot of the open. BBB fills, AAA
# expires; 03-11 has no valid close, yet the unwind close goes out there (D1 on #162) and
# fills BBB at the open of 03-12. 03-12: z -0.707, pair-1 closed, nothing opens.
# Expiry ignored: no close (03-12 is no exit), BBB stays held; the open retried under a
# new intent ID: an open pair-2 on 03-11; an update instead of a close: an UPDATE on
# 03-11; an unwind close only on a session with valid closes: a close on 03-12 whose
# fill slot lies after the period end.


def test_an_expired_leg_of_an_open_is_closed_at_the_next_decision(data_root: Path) -> None:
    path = with_days(Day(day(11), "2.58", INVALID))
    snapshot_id = snapshot(data_root, path)
    tables = tables_of(data_root, config(snapshot_id, day(2), day(5), day(12), params()))
    assert records(tables) == [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(11), CLOSE, PASSED),
    ]
    assert closes(tables) == [("pair-1", day(11), "unwind")]
    assert allocations(tables, "pair-1") == [
        (day(10), AAA, EXPIRED, day(11)),
        (day(10), BBB, FILLED, day(11)),
        (day(11), BBB, FILLED, day(12)),
    ]
    assert filled(tables, "pair-1") == {BBB: 0}


# Test 2: 03-12 y 2.45, z 0.000 under the entry fit: close on 03-12, fill slot 03-13.
# 03-13: z -0.990 under the entry fit (no exit); 03-16 is (2.58, 3.2), z -1.414 under the
# entry fit, and +0.756 (missing bar) or +0.938 (null open) under the refit of 03-13, so
# nothing opens on 03-16. The close of 03-12 expires on one or both legs at 03-13; the
# close is sent again on 03-13 and fills at the open of 03-16.
# The own close treated as done: no close on 03-13, AAA (or both legs) stays held; a
# re-send only on a session with valid closes: [missing bar] a close on 03-16 whose fill
# slot lies after the period end; a re-send only on the exit condition: no close on 03-13
# (invalid, or z -0.990) or 03-16 (z -1.414), in every variant. After a close no leg has
# a weight in force, so the strength None is the only sign of the unwind in all three
# variants; [both legs, null open] is kept by D4 on #162.

PATH_E2_BASE: Final = (Day(day(12), "2.45", "2.9"), Day(day(16), "2.58", "3.2"))
EXPIRED_CLOSE: Final = {
    "missing bar": (Day(day(13), "2.486", INVALID), (AAA,)),
    "null open": (Day(day(13), "2.486", NullOpen("3.0")), (AAA,)),
    "both legs, null open": (Day(day(13), NullOpen("2.486"), NullOpen("3.0")), (AAA, BBB)),
}


@pytest.mark.parametrize("variant", list(EXPIRED_CLOSE))
def test_an_expired_close_is_sent_again_at_the_next_decision(data_root: Path, variant: str) -> None:
    changed_day, expired_legs = EXPIRED_CLOSE[variant]
    snapshot_id = snapshot(data_root, with_days(*PATH_E2_BASE, changed_day))
    tables = tables_of(data_root, config(snapshot_id, day(2), day(5), day(16), params()))
    assert records(tables) == [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(12), CLOSE, PASSED),
        ("pair-1", day(13), CLOSE, PASSED),
    ]
    # The z-score exit, then the unwind's close sent again.
    assert closes(tables) == [
        ("pair-1", day(12), "z_score_exit"),
        ("pair-1", day(13), "unwind"),
    ]
    assert allocations(tables, "pair-1") == [
        (day(10), AAA, FILLED, day(11)),
        (day(10), BBB, FILLED, day(11)),
        *(
            (day(12), leg, EXPIRED if leg in expired_legs else FILLED, day(13))
            for leg in (AAA, BBB)
        ),
        *((day(13), leg, FILLED, day(16)) for leg in expired_legs),
    ]
    assert filled(tables, "pair-1") == {AAA: 0, BBB: 0}


# Test 3: 03-11 y 2.57, AAA with a null open: z -2.121, beyond -entry_z, on 03-11, the
# session of the unwind close; 03-12 y 2.42: z -2.121 again. Positive control: once
# pair-1 is closed, the same z opens pair-2 on 03-12 (its fill slot lies after the
# period end). An open beside the unwinding close, or a one-sided intent counted as no
# active intent, opens pair-2 on 03-11.


def test_no_open_while_an_intent_is_unwound(data_root: Path) -> None:
    path = with_days(Day(day(11), "2.57", NullOpen("3.2")), Day(day(12), "2.42", "2.9"))
    snapshot_id = snapshot(data_root, path)
    tables = tables_of(data_root, config(snapshot_id, day(2), day(5), day(12), params()))
    assert records(tables) == [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(11), CLOSE, PASSED),
        ("pair-2", day(12), OPEN, PASSED),
    ]
    assert closes(tables) == [("pair-1", day(11), "unwind")]
    assert allocations(tables, "pair-1") == [
        (day(10), AAA, EXPIRED, day(11)),
        (day(10), BBB, FILLED, day(11)),
        (day(11), BBB, FILLED, day(12)),
    ]
    assert filled(tables, "pair-1") == {BBB: 0}
    assert open_weights(tables, "pair-2") == {BBB: 1.0, AAA: pytest.approx(-0.5, rel=REL)}
    assert_fit(reference(tables, "pair-2"), day(6), 0.5, 1.0, math.sqrt(0.0002))


# Test 4 (D3 on #162): both bars are missing on 03-11, so both allocations of the open
# expire and pair-1 is final (expired), holding nothing; 03-12 y 2.42: z -2.121 opens
# pair-2. The unwind check applied to a final intent sends a close of an intent that is
# not active, which fails the run.


def test_after_an_open_whose_allocations_all_expired_a_later_decision_opens_a_new_intent(
    data_root: Path,
) -> None:
    path = with_days(Day(day(11), INVALID, INVALID), Day(day(12), "2.42", "2.9"))
    snapshot_id = snapshot(data_root, path)
    tables = tables_of(data_root, config(snapshot_id, day(2), day(5), day(12), params()))
    assert records(tables) == [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-2", day(12), OPEN, PASSED),
    ]
    assert allocations(tables, "pair-1") == [
        (day(10), AAA, EXPIRED, day(11)),
        (day(10), BBB, EXPIRED, day(11)),
    ]


# --- Scenario B: missing data (D2 on #161), per kind of invalid close -------------------
#
# Hedge lookback 5, min_observations 4 (with 3, a fit below it has 2 points and no
# residual, so a missing min_observations check could not show); history 03-02, period
# 03-05 to 03-20. y = 1.2 + 0.4x + e on the valid sessions.
# Refit 03-06 over 03-02..03-06, BBB invalid on 03-04 (AAA 2.9 there): 4 valid sessions,
#   x = [3.0, 3.2, 3.1, 3.3], e = [0.01, 0.01, -0.02, 0]: β = 0.4, mean 1.2,
#   sd = sqrt(0.0002). NaN propagating, `>` instead of `≥` or a full window leave no fit;
#   a mean per column (AAA over 5 sessions) gives β 0.333.
# 03-09, AAA invalid: no intent; a forward-filled AAA (3.3) gives z -2.83 and an open.
# Refit 03-13 over 03-09..03-13, invalid 03-09 (AAA) and 03-11 (BBB): 3 valid < 4, so the
#   fit of 03-06 stays; without the min_observations check β 0.425, sd 0.00433; a fit
#   dropped on a failed refit leaves none.
# 03-16: z = -0.035 / 0.0141421 = -2.475: open long, legs BBB +1, AAA -0.4, with the fit
#   of 03-06. 03-17: z -1.414. 03-18, BBB invalid: no intent; a forward-filled BBB gives
#   z +1.41 and a close. 03-19: z -0.283: close. 03-20: the last calendar session, no
#   refit; nothing opens.

PATH_B: Final = (
    Day(day(2), "2.41", "3.0"),
    Day(day(3), "2.49", "3.2"),
    Day(day(4), INVALID, "2.9"),
    Day(day(5), "2.42", "3.1"),
    Day(day(6), "2.52", "3.3"),
    Day(day(9), "2.48", INVALID),
    Day(day(10), "2.47", "3.2"),
    Day(day(11), INVALID, "3.0"),
    Day(day(12), "2.435", "3.1"),
    Day(day(13), "2.52", "3.3"),
    Day(day(16), "2.445", "3.2"),
    Day(day(17), "2.42", "3.1"),
    Day(day(18), INVALID, "3.0"),
    Day(day(19), "2.476", "3.2"),
    Day(day(20), "2.44", "3.1"),
)


@pytest.mark.parametrize("kind", INVALID_KINDS)
def test_invalid_closes_are_deleted_pairwise_and_block_a_decision(
    data_root: Path, kind: str
) -> None:
    # A missing or null close counts as missing, without a RuntimeWarning (module filter).
    snapshot_id = snapshot(data_root, PATH_B, kind)
    tables = tables_of(
        data_root,
        config(
            snapshot_id,
            day(2),
            day(5),
            day(20),
            params(hedge=hedge(lookback=5, min_observations=4)),
        ),
    )
    assert records(tables) == [
        ("pair-1", day(16), OPEN, PASSED),
        ("pair-1", day(19), CLOSE, PASSED),
    ]
    assert open_weights(tables, "pair-1") == {BBB: 1.0, AAA: pytest.approx(-0.4, rel=REL)}
    assert_fit(reference(tables, "pair-1"), day(6), 0.4, 1.2, math.sqrt(0.0002))


# --- Scenario C: history shorter than the lookback; the min_history boundary (D3) -------
#
# Hedge lookback 4, min_observations 3, period 03-06 to 03-10. With history start 03-04 the
# data view at the refit of 03-06 holds 3 sessions: x = [3.0, 3.1, 3.3],
# y = 0.9 + 0.6x + e with e = [0.01, -0.015, 0.005]: β = 0.6, mean 0.9,
# sd = sqrt(0.00035 / 2) = 0.0132288. A fit that requires a full window opens nothing;
# 03-02 and 03-03, before history start, would give β 0.63 if read.
# 03-09: z = -0.03 / 0.0132288 = -2.268: open long, legs BBB +1, AAA -0.6.

PATH_C: Final = (
    Day(day(2), "2.99", "3.4"),
    Day(day(3), "2.85", "3.2"),
    Day(day(4), "2.71", "3.0"),
    Day(day(5), "2.745", "3.1"),
    Day(day(6), "2.885", "3.3"),
    Day(day(9), "2.79", "3.2"),
    Day(day(10), "2.75", "3.1"),
)


def test_a_refit_on_fewer_sessions_than_the_lookback(data_root: Path) -> None:
    # [03-04, 03-06] holds exactly hedge.min_observations = 3 sessions; an exclusive
    # count or min_history = hedge.lookback would refuse the run.
    snapshot_id = snapshot(data_root, PATH_C)
    tables = tables_of(data_root, config(snapshot_id, day(4), day(6), day(10), params()))
    assert records(tables) == [("pair-1", day(9), OPEN, PASSED)]
    assert open_weights(tables, "pair-1") == {BBB: 1.0, AAA: pytest.approx(-0.6, rel=REL)}
    assert_fit(reference(tables, "pair-1"), day(6), 0.6, 0.9, math.sqrt(0.000175))


def test_a_history_of_min_observations_minus_one_sessions_fails(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, PATH_C)
    assert_fails_without_run_result(
        config(snapshot_id, day(5), day(6), day(10), params()),
        data_root,
        RunError,
        re.escape(
            "[history_start, period_start] = [2026-03-05, 2026-03-06] holds 2 sessions, "
            "the strategy needs min_history 3"
        ),
    )


# --- Scenario D: an invalid fit gives no fitted state (D8 on #161) ----------------------
#
# Hedge lookback 5, min_observations 3; history 03-02, period 03-05 to 03-16. The refit of
# 03-06 over 03-02..03-06 is degenerate:
# - "second leg constant": AAA closes 37.13 throughout; the mean of the five equal logs
#   differs from them, so Σdx² is about 9.9e-31, not 0 (D8);
# - "first leg constant": BBB closes 37.13 throughout, so the spread's sd is about 5e-16;
# - "identical legs": BBB and AAA close alike, not constant: β = 1, spread exactly 0.
# 03-09: valid closes off the degenerate line, no fitted state, no intent.
# Refit 03-13 over 03-09..03-13: x = [3.0, 3.1, 3.2, 3.3, 3.4], y = 1 + 0.5x + e with
#   e = [0.01, -0.02, 0, 0.02, -0.01]: β = 0.5, mean 1.0, sd = sqrt(0.001 / 4) = 0.0158114.
# 03-16: z = -0.04 / 0.0158114 = -2.530: open long, legs BBB +1, AAA -0.5.

CONSTANT: Final = 37.13
# The varying log closes of 03-02..03-06, by session.
FIRST_WEEK: Final = tuple(
    zip(
        (day(2), day(3), day(4), day(5), day(6)),
        ("2.51", "2.61", "2.53", "2.65", "2.58"),
        strict=True,
    )
)
SECOND_WEEK: Final = (
    Day(day(9), "2.51", "3.0"),
    Day(day(10), "2.53", "3.1"),
    Day(day(11), "2.6", "3.2"),
    Day(day(12), "2.67", "3.3"),
    Day(day(13), "2.69", "3.4"),
    Day(day(16), "2.56", "3.2"),
)
DEGENERATE: Final = {
    "second leg constant": tuple(Day(s, y, CONSTANT) for s, y in FIRST_WEEK),
    "first leg constant": tuple(Day(s, CONSTANT, y) for s, y in FIRST_WEEK),
    "identical legs": tuple(Day(s, y, y) for s, y in FIRST_WEEK),
}


@pytest.mark.parametrize("variant", sorted(DEGENERATE))
def test_a_degenerate_window_gives_no_fitted_state(data_root: Path, variant: str) -> None:
    snapshot_id = snapshot(data_root, DEGENERATE[variant] + SECOND_WEEK)
    tables = tables_of(
        data_root, config(snapshot_id, day(2), day(5), day(16), params(hedge=hedge(lookback=5)))
    )
    assert records(tables) == [("pair-1", day(16), OPEN, PASSED)]
    assert open_weights(tables, "pair-1") == {BBB: 1.0, AAA: pytest.approx(-0.5, rel=REL)}
    assert_fit(reference(tables, "pair-1"), day(13), 0.5, 1.0, math.sqrt(0.001 / 4))


# --- Total-return index (#192; D3, D7, D11 on #19) --------------------------------------
#
# A path is chosen as log total-return index. From the credit session on, the dividend
# leg's log close is that value minus STEP and the dividend is d = close * (e^STEP - 1)
# of the credit session's close, so (close + d) / close = e^STEP and the index is the
# chosen value again (to float rounding): the correct index gives the expected fit, and a
# wrong one a level off by about STEP = 0.05, 3.5 standard deviations, on some sessions.
#
# Tests 1 and 2: the index is path A with the dividend on BBB (y); closes are exp(y)
# before the ex-session and exp(y - 0.05) from it on. Correct: path A's results.
#
# Test 1: ex-session 03-05, inside the refit window of 03-06 (close of 03-05 differs from
# that of 03-04). Fit as in path A: beta 0.5, mean 1.0, sd sqrt(0.0002); open on 03-10.
# Dividends ignored, or credited one session early (03-04) or late (03-06): nothing opens
# before 03-16, with the fit of 03-13. A factor 1 + d / close of the previous session:
# the level of 03-05 on is off, beta 0.488, mean 1.035. A second dividend, ex-session
# 03-02 = history start, is not credited; credited, it raises BBB's index on every
# session and with it the mean.
#
# Test 2: ex-session 03-11, after the entry of 03-10; the frozen fit's exit on 03-16
# (z -0.297). Dividends ignored, the index rebased at the start of each window (03-16's
# four sessions start on 03-11, whose dividend then is not credited) or adjusted backward
# from the cutoff: 03-16 is off by -0.05 against the frozen mean, no close.

STEP: Final = 0.05


def dividend(instrument: Instrument, ex_session: Session, log_close: float) -> Dividend:
    """A dividend that raises the log index by STEP when credited on a session with the
    log close `log_close`."""
    return Dividend(instrument, ex_session, math.exp(log_close) * math.expm1(STEP))


def path_a_with_dividend_on_the_first_leg(ex_session: Session) -> tuple[Day, ...]:
    """Path A as the log index: BBB's log close is STEP lower from `ex_session` on."""
    days = []
    for d in PATH_A:
        assert isinstance(d.first, str)
        first = str(Decimal(d.first) - Decimal(str(STEP))) if d.session >= ex_session else d.first
        days.append(Day(d.session, first, d.second))
    return tuple(days)


def log_close_of_first(path: tuple[Day, ...], session: Session) -> float:
    (cell,) = [d.first for d in path if d.session == session]
    assert isinstance(cell, str)
    return float(cell)


def test_a_dividend_in_the_refit_window_enters_the_fit(data_root: Path) -> None:
    path = path_a_with_dividend_on_the_first_leg(day(5))
    dividends = (
        dividend(BBB, day(2), log_close_of_first(path, day(2))),
        dividend(BBB, day(5), log_close_of_first(path, day(5))),
    )
    snapshot_id = snapshot(data_root, path, dividends=dividends)
    tables = tables_of(data_root, config(snapshot_id, day(2), day(5), day(16), params()))
    assert records(tables) == [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(16), CLOSE, PASSED),
    ]
    assert_fit(reference(tables, "pair-1"), day(6), 0.5, 1.0, math.sqrt(0.0002))


def test_a_dividend_after_the_refit_keeps_the_exit_on_the_frozen_level(data_root: Path) -> None:
    path = path_a_with_dividend_on_the_first_leg(day(11))
    dividends = (dividend(BBB, day(11), log_close_of_first(path, day(11))),)
    snapshot_id = snapshot(data_root, path, dividends=dividends)
    tables = tables_of(data_root, config(snapshot_id, day(2), day(5), day(16), params()))
    assert records(tables) == [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(16), CLOSE, PASSED),
    ]
    assert_fit(reference(tables, "pair-1"), day(6), 0.5, 1.0, math.sqrt(0.0002))


# Test 3: AAA (x) has no bar on its ex-session 03-05, so the dividend is credited on
# 03-06, in the return from 03-04. History 03-03; the refit of 03-06 uses the valid
# sessions 03-03, 03-04, 03-06: index x = [3.0, 3.1, 3.3], y = 0.9 + 0.6x + e with
# e = [0.01, -0.015, 0.005] (scenario C): beta 0.6, mean 0.9, sd sqrt(0.000175).
# AAA's log close is x - 0.05 from 03-06 on. 03-09: z -2.268, open long.
# The dividend dropped over the gap: nothing opens; credited twice: beta 0.515, mean
# 1.157; a factor 1 + d / close of 03-04, the stale close: beta 0.584, mean 0.947.

PATH_GAP: Final = (
    Day(day(3), "2.71", "3.0"),
    Day(day(4), "2.745", "3.1"),
    Day(day(5), "2.8", INVALID),
    Day(day(6), "2.885", "3.25"),
    Day(day(9), "2.79", "3.15"),
    Day(day(10), "2.75", "3.05"),
)


def test_a_dividend_in_a_gap_is_credited_at_the_next_valid_close(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, PATH_GAP, dividends=(dividend(AAA, day(5), 3.25),))
    tables = tables_of(data_root, config(snapshot_id, day(3), day(5), day(10), params()))
    assert records(tables) == [("pair-1", day(9), OPEN, PASSED)]
    assert_fit(reference(tables, "pair-1"), day(6), 0.6, 0.9, math.sqrt(0.000175))


# --- Time stop with cooldown (#193; D2-D9 on #189) -------------------------------------
#
# Fit of 03-06 as in path A: beta 0.5, mean 1, sd sqrt(0.0002), so z = (y - 0.5x - 1) /
# 0.0141421 while no later valid refit replaces it. The holding length at a decision is
# the number of calendar sessions from the open's decision session to it (D8 on #189); a
# time stop with `sessions` N fires at the first decision where it is >= N.


def time_stop(sessions: Any, cooldown: Any, **changes: Any) -> dict[str, Any]:
    """An exit spec of kind `time_stop` (#193)."""
    return {"kind": "time_stop", "sessions": sessions, "cooldown": cooldown} | changes


def with_time_stop(sessions: int, cooldown: str) -> dict[str, Any]:
    return params(exits=[time_stop(sessions, cooldown)])


# Test 1: path A with AAA's bar missing on 03-12, N = 3. Holding length 1 on 03-11, 2 on
# 03-12 (no valid close), 3 on 03-13: close on 03-13 = 03-10 + 3, z there -0.990 under
# the entry fit, so no z-score exit. Counting from the fill session (03-11 under
# (1, open)), > instead of >=, or counting only sessions with valid closes (03-11, 03-13,
# 03-16) close on 03-16, where the z-score exit (-0.297) fires too.
# The refit of 03-13 has the valid sessions 03-10, 03-11, 03-13: x = [3.1, 3.2, 3.0],
#   y = [2.516, 2.58, 2.486]; Sxx = 0.02, Sxy = 0.0094, beta 0.47; s = [1.059, 1.076,
#   1.076], mean 1.070333, sd sqrt(867) / 3000 = 0.0098150.
# 03-16 (2.5958, 3.2): s = 1.0918, z = +2.187: open short pair-2.
# Fills: under (1, open) the open fills on 03-11 and the close on 03-16; under (0, close)
# on 03-10 and 03-13. Both are 3 sessions apart, as D8 on #189 intends.

PATH_STOP: Final = with_days(Day(day(12), "2.44", INVALID))
STOP_FILLS: Final = {
    FillConvention(1, PriceField.OPEN): (day(11), day(16)),
    FillConvention(0, PriceField.CLOSE): (day(10), day(13)),
}


@pytest.mark.parametrize(
    "convention", list(STOP_FILLS), ids=lambda c: f"{c.bar_offset}-{c.price_field}"
)
def test_the_time_stop_fires_at_the_configured_holding_length(
    data_root: Path, convention: FillConvention
) -> None:
    snapshot_id = snapshot(data_root, PATH_STOP)
    run_config = config(snapshot_id, day(2), day(5), day(16), with_time_stop(3, "none"))
    tables = tables_of(data_root, replace(run_config, fill_convention=convention))
    assert records(tables) == [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(13), CLOSE, PASSED),
        ("pair-2", day(16), OPEN, PASSED),
    ]
    assert closes(tables) == [("pair-1", day(13), "time_stop")]
    open_fill, close_fill = STOP_FILLS[convention]
    assert allocations(tables, "pair-1") == [
        (day(10), AAA, FILLED, open_fill),
        (day(10), BBB, FILLED, open_fill),
        (day(13), AAA, FILLED, close_fill),
        (day(13), BBB, FILLED, close_fill),
    ]
    assert_fit(reference(tables, "pair-2"), day(13), 0.47, 3.211 / 3, math.sqrt(867) / 3000)


# Test 2: the same path, N = 2: holding length 2 on 03-12, which has no valid close; the
# close goes out there and fills at the open of 03-13. A time stop gated on the closes
# fires on 03-13 instead. 03-13: z +0.577 under the refit of 03-13, nothing opens.


def test_the_time_stop_fires_on_a_session_without_a_valid_close(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, PATH_STOP)
    tables = tables_of(
        data_root, config(snapshot_id, day(2), day(5), day(16), with_time_stop(2, "none"))
    )
    assert records(tables) == [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(12), CLOSE, PASSED),
        ("pair-2", day(16), OPEN, PASSED),
    ]
    assert closes(tables) == [("pair-1", day(12), "time_stop")]
    assert allocations(tables, "pair-1") == [
        (day(10), AAA, FILLED, day(11)),
        (day(10), BBB, FILLED, day(11)),
        (day(12), AAA, FILLED, day(13)),
        (day(12), BBB, FILLED, day(13)),
    ]


# Test 3: cooldown, N = 1, period 03-05 to 03-23. LOW = (2.47, 3.0) has z -2.121 under the
# fit of 03-06. 03-17..03-20 repeat 03-03..03-06, so the refit of 03-20 is the fit of
# 03-06 again (refit session 03-20); under it 03-20 has z 0 and 03-23 (LOW) -2.121. With
# hedge lookback 4 the z of a refit session's own close is at most 1.5 in absolute value, so
# no open can happen on the refit session itself (D1 on #193).
# Variant "invalid refit": LOW on 03-10..03-13 and 03-16. pair-1 opens on 03-10 and is
#   stopped on 03-11 (c). The refit of 03-13 sees both legs constant, so it is invalid and
#   the fit of 03-06 stays. With `none` the z of -2.121 reopens on 03-12, and pair-3 on
#   03-16, which the z-score exit closes on 03-17 (z +0.707). With `until_refit` the
#   first open is on 03-23. Cooldown ignored: an open on 03-12; lifted by the invalid
#   refit: an open on 03-16.
# Variant "stop on a refit session": 03-10..03-13 = (2.58, 3.2), (2.53, 3.1), (2.42, 2.9),
#   (2.49, 3.0), z -1.414, -1.414, -2.121, -0.707 under the fit of 03-06: pair-1 opens on
#   03-12 and is stopped on 03-13 (c), a refit session. Refit 03-13: x = [3.2, 3.1, 2.9,
#   3.0], y = [2.58, 2.53, 2.42, 2.49]; Sxx = 0.05, Sxy = 0.026, beta 0.52; s = [0.916,
#   0.918, 0.912, 0.93], mean 0.919, sd sqrt(0.00006) = 0.0077460. Under it 03-16 (2.45,
#   3.0) has z -3.744, 03-17 +4.002, 03-18 +3.486 and 03-19 -0.129. With `none`: pair-2
#   opens on 03-16 and closes on the z-score exit on 03-17, pair-3 opens short on 03-18
#   and closes on 03-19. With `until_refit` the first open is on 03-23. Lifted by the
#   refit of c itself: an open on 03-16.
# Each `none` case is the positive control of its `until_refit` case.

LOW: Final = ("2.47", "3.0")
FIT_WEEK: Final = tuple((d.first, d.second) for d in PATH_A[1:5])


def cooldown_path(
    second_week: tuple[tuple[str, str], ...], monday: tuple[str, str]
) -> tuple[Day, ...]:
    """Path A up to 03-09, then `second_week` on 03-10..03-13, `monday` on 03-16, the
    window of 03-03..03-06 on 03-17..03-20 and LOW on 03-23."""
    tail = (*second_week, monday, *FIT_WEEK, LOW)
    sessions = (
        day(10),
        day(11),
        day(12),
        day(13),
        day(16),
        day(17),
        day(18),
        day(19),
        day(20),
        day(23),
    )
    return PATH_A[:6] + tuple(Day(s, y, x) for s, (y, x) in zip(sessions, tail, strict=True))


COOLDOWN_PATHS: Final = {
    "invalid refit": cooldown_path((LOW,) * 4, LOW),
    "stop on a refit session": cooldown_path(
        (("2.58", "3.2"), ("2.53", "3.1"), ("2.42", "2.9"), ("2.49", "3.0")), ("2.45", "3.0")
    ),
}
COOLDOWN_RECORDS: Final = {
    ("invalid refit", "none"): [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(11), CLOSE, PASSED),
        ("pair-2", day(12), OPEN, PASSED),
        ("pair-2", day(13), CLOSE, PASSED),
        ("pair-3", day(16), OPEN, PASSED),
        ("pair-3", day(17), CLOSE, PASSED),
        ("pair-4", day(23), OPEN, PASSED),
    ],
    ("invalid refit", "until_refit"): [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(11), CLOSE, PASSED),
        ("pair-2", day(23), OPEN, PASSED),
    ],
    ("stop on a refit session", "none"): [
        ("pair-1", day(12), OPEN, PASSED),
        ("pair-1", day(13), CLOSE, PASSED),
        ("pair-2", day(16), OPEN, PASSED),
        ("pair-2", day(17), CLOSE, PASSED),
        ("pair-3", day(18), OPEN, PASSED),
        ("pair-3", day(19), CLOSE, PASSED),
        ("pair-4", day(23), OPEN, PASSED),
    ],
    ("stop on a refit session", "until_refit"): [
        ("pair-1", day(12), OPEN, PASSED),
        ("pair-1", day(13), CLOSE, PASSED),
        ("pair-2", day(23), OPEN, PASSED),
    ],
}


# The exit reason of each close of COOLDOWN_RECORDS, in order: an open on the session after
# its decision is closed there by the z-score exit, which takes precedence over the time
# stop (D9 on #189).
COOLDOWN_EXIT_REASONS: Final = {
    ("invalid refit", "none"): ["time_stop", "time_stop", "z_score_exit"],
    ("invalid refit", "until_refit"): ["time_stop"],
    ("stop on a refit session", "none"): ["time_stop", "z_score_exit", "z_score_exit"],
    ("stop on a refit session", "until_refit"): ["time_stop"],
}


@pytest.mark.parametrize(("variant", "cooldown"), list(COOLDOWN_RECORDS))
def test_a_cooldown_until_refit_waits_for_a_valid_refit_after_the_stop(
    data_root: Path, variant: str, cooldown: str
) -> None:
    snapshot_id = snapshot(data_root, COOLDOWN_PATHS[variant])
    tables = tables_of(
        data_root, config(snapshot_id, day(2), day(5), day(23), with_time_stop(1, cooldown))
    )
    assert records(tables) == COOLDOWN_RECORDS[(variant, cooldown)]
    assert [reason for _, _, reason in closes(tables)] == COOLDOWN_EXIT_REASONS[(variant, cooldown)]


# Test 4: the path of scenario E, test 3: AAA's open of pair-1 expires on 03-11, so pair-1
# is being unwound when its holding length reaches N = 1; only the unwind's close goes
# out, without a cooldown, and the z of -2.121 opens pair-2 on 03-12. Exits evaluated on
# an unwinding intent set the cooldown from 03-11 (no pair-2 before the refit of 03-13)
# or send a second record for pair-1 (the run fails).


def test_an_unwinding_intent_is_not_stopped(data_root: Path) -> None:
    path = with_days(Day(day(11), "2.57", NullOpen("3.2")), Day(day(12), "2.42", "2.9"))
    snapshot_id = snapshot(data_root, path)
    tables = tables_of(
        data_root, config(snapshot_id, day(2), day(5), day(12), with_time_stop(1, "until_refit"))
    )
    assert records(tables) == [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(11), CLOSE, PASSED),
        ("pair-2", day(12), OPEN, PASSED),
    ]
    assert closes(tables) == [("pair-1", day(11), "unwind")]


# Test 5: path A up to 03-06, then LOW on 03-09 and 03-10, (2.47, AAA with a null open at
# log 3.0) on 03-11 and LOW on 03-12; N = 1, period end 03-12. pair-1 opens on 03-09
# (z -2.121) and is stopped on 03-10 (z -2.121, no z-score exit). Its close expires on AAA
# at the open of 03-11 and is sent again on 03-11 by the unwind; it fills on 03-12. On
# 03-12 the z of -2.121 under the fit of 03-06 opens pair-2 with `none` (the positive
# control) and nothing with `until_refit`. A cooldown lost when the close is re-sent
# opens pair-2 with `until_refit` too.

PATH_RESENT: Final = (
    *PATH_A[:5],
    Day(day(9), *LOW),
    Day(day(10), *LOW),
    Day(day(11), "2.47", NullOpen("3.0")),
    Day(day(12), *LOW),
)
RESENT_RECORDS: Final = [
    ("pair-1", day(9), OPEN, PASSED),
    ("pair-1", day(10), CLOSE, PASSED),
    ("pair-1", day(11), CLOSE, PASSED),
]


@pytest.mark.parametrize(
    ("cooldown", "reopened"),
    [("none", [("pair-2", day(12), OPEN, PASSED)]), ("until_refit", [])],
)
def test_the_cooldown_holds_after_an_expired_time_stop_close_is_sent_again(
    data_root: Path, cooldown: str, reopened: list[Any]
) -> None:
    snapshot_id = snapshot(data_root, PATH_RESENT)
    tables = tables_of(
        data_root, config(snapshot_id, day(2), day(5), day(12), with_time_stop(1, cooldown))
    )
    assert records(tables) == RESENT_RECORDS + reopened
    # The time stop, then the unwind's close sent again.
    assert closes(tables) == [("pair-1", day(10), "time_stop"), ("pair-1", day(11), "unwind")]
    assert allocations(tables, "pair-1") == [
        (day(9), AAA, FILLED, day(10)),
        (day(9), BBB, FILLED, day(10)),
        (day(10), AAA, EXPIRED, day(11)),
        (day(10), BBB, FILLED, day(11)),
        (day(11), AAA, FILLED, day(12)),
    ]


# Test 6: path A plus 03-17 = (2.55, 3.2), N = 4 with `until_refit`. On 03-16 the z-score
# exit (z -0.297) and the time stop (holding length 4) both fire: one close, without a
# cooldown. 03-17: z under the refit of 03-13 (beta 0.45, mean 1.133, sd 0.0082865) is
# (2.55 - 1.44 - 1.133) / 0.0082865 = -2.776: open long pair-2. Two records for pair-1
# fail the run; a cooldown after the z-score exit, or the time stop evaluated first,
# leave no open on 03-17.


def test_a_z_score_exit_and_a_time_stop_on_one_session_close_once_without_cooldown(
    data_root: Path,
) -> None:
    snapshot_id = snapshot(data_root, (*PATH_A, Day(day(17), "2.55", "3.2")))
    tables = tables_of(
        data_root, config(snapshot_id, day(2), day(5), day(17), with_time_stop(4, "until_refit"))
    )
    assert records(tables) == [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(16), CLOSE, PASSED),
        ("pair-2", day(17), OPEN, PASSED),
    ]
    assert closes(tables) == [("pair-1", day(16), "z_score_exit")]


# --- Rolling and exponentially weighted z-score statistics (#215; D5-D7, D12-D16 on #212) -
#
# The z-score of a decision is recomputed over the last `z_score.lookback` calendar sessions
# up to and including the decision session, on the valid sessions only (no forward fill),
# with the β of the fitted state in use: the current one at an entry, the intent's at an
# exit. The strategy reference records the mean and sd of the open's decision (D16).
#
# Test 1, "rolling" (lookback 8, min_observations 6), hedge lookback 4 and min_observations
# 3, history 03-02, period 03-09 to 03-18; AAA is invalid on 03-04. min_history is
# max(3, 6) = 6 and [03-02, 03-09] holds exactly 6 sessions; a sum 3 + 6 refuses the run
# (D3 on #215).
# Refit 03-09 over 03-04..03-09 (valid 03-05, 06, 09): β 0.4405, frozen mean 1.193 and sd
#   0.000779. Refit 03-13 over 03-10..03-13 gives another β.
# z under "rolling": 03-09 none (5 valid levels < 6); 03-10 +0.877; 03-11 +1.564; 03-12
#   -2.247: open long, window 03-03..03-12 with 7 valid levels, mean 1.1852, sd 0.0216939;
#   03-13 -1.522; 03-16 -0.303: close.
# Wrong implementations (scratch model): the kind ignored (frozen statistics) opens on
#   03-11; ddof 0 records sd 0.0200846; a window that ends on the previous session opens
#   on 03-11; the last 8 valid levels instead of 8 calendar sessions (03-02 enters) mean
#   1.1853844, sd 0.0200914; a forward-filled level on 03-04 mean 1.1856125; the exit on
#   the entry's mean and sd: z -2.415 on 03-13 and -0.802 on 03-16, close on 03-17; the
#   exit on the refit of 03-13's β: z -0.859 on 03-13 and -1.304 on 03-16, close on 03-17.

PATH_ROLLING: Final = (
    Day(day(2), "2.6183", "3.25"),
    Day(day(3), "2.51", "3.0"),
    Day(day(4), "2.5816", INVALID),
    Day(day(5), "2.5581", "3.1"),
    Day(day(6), "2.6462", "3.3"),
    Day(day(9), "2.6035", "3.2"),
    Day(day(10), "2.5596", "3.1"),
    Day(day(11), "2.608", "3.2"),
    Day(day(12), "2.4139", "2.9"),
    Day(day(13), "2.4543", "3.0"),
    Day(day(16), "2.5774", "3.2"),
    Day(day(17), "2.5592", "3.1"),
    Day(day(18), "2.5755", "3.15"),
)


def test_a_rolling_z_score_recomputes_mean_and_sd_at_every_decision(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, PATH_ROLLING)
    tables = tables_of(
        data_root, config(snapshot_id, day(2), day(9), day(18), params(z_score=rolling()))
    )
    assert records(tables) == [
        ("pair-1", day(12), OPEN, PASSED),
        ("pair-1", day(16), CLOSE, PASSED),
    ]
    assert open_weights(tables, "pair-1") == {BBB: 1.0, AAA: pytest.approx(-0.4405, rel=REL)}
    assert_fit(reference(tables, "pair-1"), day(9), 0.4405, 1.1852, 0.021693893149916665)


# Test 2, "ewm" (lookback 10, min_observations 6, half_life 8), history 03-02, period 03-09
# to 03-17; AAA is invalid on 03-11. The refit of 03-13 over 03-10..03-13 (valid 03-10,
# 12, 13) gives β 0.521. 03-16: z -2.141, open long; the window 03-03..03-16 holds 9 valid
# levels with ages 9, 8, 7, 6, 5, 4, 2, 1, 0 calendar sessions: weighted mean 0.9270177,
# reliability-weighted sd 0.0194894. 03-17: z +0.350, close.
# Wrong implementations (scratch model): equal weights mean 0.9296333, sd 0.0166579; ages
#   in rows (the gap closed) mean 0.9274203, sd 0.0190916; no bias correction sd
#   0.0182964, smaller by sqrt(V1² / (V1² - V2)) = sqrt(1.1347) = 1.0652; the half-life
#   applied inverted (weights 2^(age / half_life)) sd 0.0137941; the kind ignored opens
#   on 03-12. On a window without a gap the weighted mean and sd equal pandas'
#   ewm(halflife, adjust=True).mean() and .std(bias=False).

PATH_EWM: Final = (
    Day(day(2), "2.6268", "3.25"),
    Day(day(3), "2.4997", "3.0"),
    Day(day(4), "2.6033", "3.2"),
    Day(day(5), "2.5488", "3.1"),
    Day(day(6), "2.6557", "3.3"),
    Day(day(9), "2.6022", "3.2"),
    Day(day(10), "2.5501", "3.1"),
    Day(day(11), "2.604", INVALID),
    Day(day(12), "2.4975", "3.0"),
    Day(day(13), "2.5491", "3.1"),
    Day(day(16), "2.5525", "3.2"),
    Day(day(17), "2.5491", "3.1"),
)


def test_an_ewm_z_score_records_the_reliability_weighted_sd(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, PATH_EWM)
    z_score = ewm(lookback=10, half_life=8)
    tables = tables_of(
        data_root, config(snapshot_id, day(2), day(9), day(17), params(z_score=z_score))
    )
    assert records(tables) == [
        ("pair-1", day(16), OPEN, PASSED),
        ("pair-1", day(17), CLOSE, PASSED),
    ]
    assert_fit(
        reference(tables, "pair-1"), day(13), 0.521, 0.9270176934349056, 0.019489399335020346
    )


# Test 3: path of test 1, period 03-11 to 03-18 (history 03-02 holds 8 sessions). The refit
# of 03-11 is valid; the window of 03-12 holds 7 valid levels (03-04 invalid), z -2.242.
# With min_observations 7 it opens (the positive control); with 8 no decision has a
# z-score until 03-16, and none reaches entry_z. `>` instead of `>=` leaves the control
# without an intent; the check ignored opens with 8.


@pytest.mark.parametrize(
    ("min_observations", "expected"),
    [
        (7, [("pair-1", day(12), OPEN, PASSED), ("pair-1", day(16), CLOSE, PASSED)]),
        (8, []),
    ],
)
def test_a_z_score_needs_min_observations_valid_levels_in_the_window(
    data_root: Path, min_observations: int, expected: list[Any]
) -> None:
    snapshot_id = snapshot(data_root, PATH_ROLLING)
    strategy_params = params(z_score=rolling(min_observations=min_observations))
    tables = tables_of(data_root, config(snapshot_id, day(2), day(11), day(18), strategy_params))
    assert records(tables) == expected


# Test 4: path A up to 03-06, then both legs flat (2.572, 3.15) on 03-09..03-17; "rolling"
# with lookback 7 and min_observations 3, period 03-06 to 03-17. The refit of 03-06 is path
# A's (β 0.5, mean 1); the refit of 03-13 sees both legs constant and keeps it. On 03-17
# the window holds 7 equal spread values: no z-score. Without the check on the inputs the
# mean of the 7 equal floats differs from them in the last bit, every deviation is the same
# d, and z = -sqrt(6/7) = -0.926; `entry_z` 0.9 lets that rounding noise open. Before 03-17
# |z| <= 0.378. Positive control: BBB 2.562 on 03-17, z -2.268, opens.

PATH_FLAT: Final = (
    *PATH_A[:5],
    *(Day(day(d), "2.572", "3.15") for d in (9, 10, 11, 12, 13, 16, 17)),
)


@pytest.mark.parametrize(
    ("last", "expected"),
    [("2.572", []), ("2.562", [("pair-1", day(17), OPEN, PASSED)])],
)
def test_a_constant_spread_over_the_window_gives_no_z_score(
    data_root: Path, last: str, expected: list[Any]
) -> None:
    path = (*PATH_FLAT[:-1], Day(day(17), last, "3.15"))
    snapshot_id = snapshot(data_root, path)
    strategy_params = params(
        z_score=rolling(lookback=7, min_observations=3), entry_z="0.9", exit_z="0.5"
    )
    tables = tables_of(data_root, config(snapshot_id, day(2), day(6), day(17), strategy_params))
    assert records(tables) == expected


# Test 7: min_history = max(hedge.min_observations, z_score.min_observations) = max(3, 6)
# (D3 on #215). History from 03-03 holds 5 sessions and fails; test 1 runs on exactly 6.


def test_min_history_covers_z_score_min_observations(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, PATH_ROLLING)
    assert_fails_without_run_result(
        config(snapshot_id, day(3), day(9), day(18), params(z_score=rolling())),
        data_root,
        RunError,
        re.escape(
            "[history_start, period_start] = [2026-03-03, 2026-03-09] holds 5 sessions, "
            "the strategy needs min_history 6"
        ),
    )


# --- fit_on "returns": a gap, min_observations and min_history (#413) --------------------
#
# PATH_ROLLING, hedge lookback 4 returns (5 sessions), history 03-02, refit 03-06 (the
# period's first session) over 03-02..03-06; AAA is invalid on 03-04. The valid levels of
# 03-02, 03-03, 03-05 and 03-06 give 3 returns, 03-03 to 03-05 one multi-session return:
# BBB -0.1083, 0.0481, 0.0881 and AAA -0.25, 0.1, 0.2. OLS with intercept: Sxy = 0.04904,
# Sxx = 0.335 / 3, β = 0.43916417910447761; in levels, the spread BBB - β · AAA at the four
# valid sessions has mean 1.1942932835820896 and sd 0.0029876462803149564 (exact decimal
# arithmetic, scratch script in the PR of #413). Wrong implementations: calendar-adjacent
# returns only (2 returns) give no fit with min_observations 3; OLS on levels gives β 0.44303;
# the moments of the returns' spread differ by orders of magnitude.

GAP_FIT: Final = (0.43916417910447761, 1.1942932835820896, 0.0029876462803149564)


def returns_fit_record(data_root: Path, history_start: Session, **hedge_changes: Any) -> Any:
    snapshot_id = snapshot(data_root, PATH_ROLLING)
    strategy_params = params(hedge=hedge(fit_on="returns", **hedge_changes))
    run_config = config(snapshot_id, history_start, day(6), day(9), strategy_params)
    (record,) = (r for r in traced(data_root, run_config, frozenset({"fit"})).trace["fit"])
    assert record["session"] == day(6)
    return record


def test_returns_span_a_gap_as_one_multi_session_return(data_root: Path) -> None:
    record = returns_fit_record(data_root, day(2), lookback=4, min_observations=3)
    assert record["valid"] is True
    hedge_ratio, mean, standard_deviation = GAP_FIT
    assert record["hedge_ratio"] == pytest.approx(hedge_ratio, rel=REL)
    assert record["mean"] == pytest.approx(mean, rel=REL)
    assert record["standard_deviation"] == pytest.approx(standard_deviation, rel=REL)


def test_min_observations_counts_returns(data_root: Path) -> None:
    # The same window has 4 valid levels but 3 returns: min_observations 4 gives no fit.
    record = returns_fit_record(data_root, day(2), lookback=4, min_observations=4)
    assert (record["valid"], record["hedge_ratio"]) == (False, None)


def test_min_history_under_returns_counts_the_level_before_the_first_return(
    data_root: Path,
) -> None:
    # min_history is min_observations + 1 = 4; [03-04, 03-06] holds 3 sessions. Under
    # "levels" min_history 3 would let it run.
    snapshot_id = snapshot(data_root, PATH_ROLLING)
    strategy_params = params(hedge=hedge(fit_on="returns", lookback=4, min_observations=3))
    assert_fails_without_run_result(
        config(snapshot_id, day(4), day(6), day(9), strategy_params),
        data_root,
        RunError,
        re.escape(
            "[history_start, period_start] = [2026-03-04, 2026-03-06] holds 3 sessions, "
            "the strategy needs min_history 4"
        ),
    )


# --- Parameters (test 6) and required instruments (D1 on #161) --------------------------
#
# The groups `hedge` and `z_score` are shared with ResidualPairsTrading (module
# `pair_signal`); their key rules and bounds are tested here only (D6 on #213).
HEDGE_KEYS: Final = (
    "hedge: parameters must be exactly ['fit_on', 'kind', 'lookback', 'min_observations']"
)
HEDGE_KINDS: Final = "hedge: kind must be one of ['ols', 'pca']"
Z_SCORE_KINDS: Final = "z_score: kind must be one of ['frozen', 'rolling', 'ewm']"


Z_THRESHOLD: Final = {"kind": "z_threshold", "entry_z": "2"}
Z_REVERSAL: Final = {"kind": "z_reversal", "min_decline": "0"}
COST_FILTER: Final = {
    "kind": "cost_filter",
    "min_gain_cost_ratio": "1.5",
    "expected_holding_days": 10,
}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"exit_z": "2"}, "exit_z must satisfy 0 <= exit_z < entry_z (2), got '2'"),
        ({"exit_z": "-0.1"}, "exit_z must satisfy 0 <= exit_z < entry_z (2), got '-0.1'"),
        (
            {"entry_conditions": [{"kind": "z_threshold", "entry_z": "0"}]},
            "entry_conditions[0]: entry_z must be > 0, got '0'",
        ),
        ({"hedge": 3}, "hedge must be a table, got 3"),
        ({"hedge": hedge(kind="tls")}, f"{HEDGE_KINDS}, got 'tls'"),
        # `kind` is checked before the keys.
        (
            {"hedge": {"lookback": 4, "min_observations": 3}},
            f"{HEDGE_KINDS}, got None",
        ),
        # A table as `kind` is refused, not a TypeError from an unhashable key.
        (
            {"hedge": hedge(kind={"name": "ols"})},
            f"{HEDGE_KINDS}, got mappingproxy({{'name': 'ols'}})",
        ),
        (
            {"hedge": {"kind": "ols", "fit_on": "levels", "lookback": 4}},
            f"{HEDGE_KEYS}, got ['fit_on', 'kind', 'lookback']",
        ),
        # `fit_on` is required, without a default (#413).
        (
            {"hedge": {"kind": "pca", "lookback": 4, "min_observations": 3}},
            f"{HEDGE_KEYS}, got ['kind', 'lookback', 'min_observations']",
        ),
        (
            {"hedge": hedge(fit_on="prices")},
            "hedge: fit_on must be one of ['levels', 'returns'], got 'prices'",
        ),
        (
            {"hedge": hedge(fit_on={"on": "levels"})},
            "hedge: fit_on must be one of ['levels', 'returns'], "
            "got mappingproxy({'on': 'levels'})",
        ),
        (
            {"hedge": hedge(half_life=1)},
            f"{HEDGE_KEYS}, got ['fit_on', 'half_life', 'kind', 'lookback', 'min_observations']",
        ),
        ({"hedge": hedge(lookback=2, min_observations=2)}, "hedge: lookback must be >= 3, got 2"),
        (
            {"hedge": hedge(min_observations=2)},
            "hedge: min_observations must satisfy 3 <= min_observations <= lookback (4), got 2",
        ),
        (
            {"hedge": hedge(min_observations=5)},
            "hedge: min_observations must satisfy 3 <= min_observations <= lookback (4), got 5",
        ),
        ({"z_score": 3}, "z_score must be a table, got 3"),
        ({"z_score": {"kind": "ewma"}}, f"{Z_SCORE_KINDS}, got 'ewma'"),
        (
            {"z_score": {"kind": "frozen", "lookback": 20}},
            "z_score: parameters must be exactly ['kind'], got ['kind', 'lookback']",
        ),
        # Test 9 of #215: the keys and bounds of "rolling" and "ewm" (table on #212).
        (
            {"z_score": rolling(half_life=2)},
            "z_score: parameters must be exactly ['kind', 'lookback', 'min_observations'], "
            "got ['half_life', 'kind', 'lookback', 'min_observations']",
        ),
        (
            {"z_score": ewm(half_life=None)},
            "z_score: parameters must be exactly ['half_life', 'kind', 'lookback', "
            "'min_observations'], got ['kind', 'lookback', 'min_observations']",
        ),
        ({"z_score": rolling(lookback=2)}, "z_score: lookback must be >= 3, got 2"),
        ({"z_score": rolling(lookback=8.5)}, "z_score: lookback must be an int, got 8.5"),
        (
            {"z_score": rolling(min_observations=2)},
            "z_score: min_observations must satisfy 3 <= min_observations <= lookback (8), got 2",
        ),
        (
            {"z_score": ewm(min_observations=9)},
            "z_score: min_observations must satisfy 3 <= min_observations <= lookback (8), got 9",
        ),
        ({"z_score": ewm(half_life=0)}, "z_score: half_life must be >= 1, got 0"),
        ({"z_score": ewm(half_life=1.5)}, "z_score: half_life must be an int, got 1.5"),
        # Entry conditions (#297): the array, its kinds and keys, one `z_threshold`.
        (
            {"entry_conditions": "z"},
            "entry_conditions must be a non-empty array of tables, got 'z'",
        ),
        ({"entry_conditions": []}, "entry_conditions must be a non-empty array of tables, got ()"),
        (
            {"entry_conditions": [3]},
            "entry_conditions[0]: an entry condition must be a table, got 3",
        ),
        (
            {"entry_conditions": [{"kind": "ratchet", "entry_z": "2"}]},
            "entry_conditions[0]: kind must be one of ['cost_filter', 'z_reversal', "
            "'z_threshold'], got 'ratchet'",
        ),
        (
            {"entry_conditions": [{"entry_z": "2"}]},
            "entry_conditions[0]: kind must be one of ['cost_filter', 'z_reversal', "
            "'z_threshold'], got None",
        ),
        (
            {"entry_conditions": [{"kind": "z_threshold"}]},
            "entry_conditions[0]: parameters must be exactly ['entry_z', 'kind'], got ['kind']",
        ),
        (
            {"entry_conditions": [{"kind": "z_threshold", "entry_z": "2", "ratio": "1"}]},
            "entry_conditions[0]: parameters must be exactly ['entry_z', 'kind'], "
            "got ['entry_z', 'kind', 'ratio']",
        ),
        (
            {"entry_conditions": [{"kind": "z_threshold", "entry_z": "2"}] * 2},
            "entry_conditions[1]: a second condition of kind 'z_threshold'",
        ),
        (
            {"entry_conditions": [{"kind": "z_threshold", "entry_z": "-1"}]},
            "entry_conditions[0]: entry_z must be > 0, got '-1'",
        ),
        (
            {"entry_conditions": [COST_FILTER]},
            "entry_conditions needs one condition of kind 'z_threshold'",
        ),
        (
            {"entry_conditions": [Z_THRESHOLD, COST_FILTER, COST_FILTER]},
            "entry_conditions[2]: a second condition of kind 'cost_filter'",
        ),
        (
            {"entry_conditions": [Z_THRESHOLD, {"kind": "cost_filter"}]},
            "entry_conditions[1]: parameters must be exactly ['expected_holding_days', "
            "'kind', 'min_gain_cost_ratio'], got ['kind']",
        ),
        (
            {"entry_conditions": [Z_THRESHOLD, COST_FILTER | {"entry_z": "2"}]},
            "entry_conditions[1]: parameters must be exactly ['expected_holding_days', "
            "'kind', 'min_gain_cost_ratio'], got ['entry_z', 'expected_holding_days', "
            "'kind', 'min_gain_cost_ratio']",
        ),
        (
            {"entry_conditions": [Z_THRESHOLD, COST_FILTER | {"min_gain_cost_ratio": "0"}]},
            "entry_conditions[1]: min_gain_cost_ratio must be > 0, got '0'",
        ),
        (
            {"entry_conditions": [Z_THRESHOLD, COST_FILTER | {"min_gain_cost_ratio": 1.5}]},
            "entry_conditions[1]: min_gain_cost_ratio must be a Decimal or a str, got 1.5",
        ),
        (
            {"entry_conditions": [Z_THRESHOLD, COST_FILTER | {"expected_holding_days": 0}]},
            "entry_conditions[1]: expected_holding_days must be >= 1, got 0",
        ),
        (
            {"entry_conditions": [Z_THRESHOLD, COST_FILTER | {"expected_holding_days": True}]},
            "entry_conditions[1]: expected_holding_days must be an int, got True",
        ),
        (
            {"entry_conditions": [Z_THRESHOLD, COST_FILTER | {"expected_holding_days": "10"}]},
            "entry_conditions[1]: expected_holding_days must be an int, got '10'",
        ),
        # `exit_z` is checked against the `z_threshold`'s `entry_z`.
        (
            {"entry_conditions": [{"kind": "z_threshold", "entry_z": "0.5"}]},
            "exit_z must satisfy 0 <= exit_z < entry_z (0.5), got '0.5'",
        ),
        ({"pair": ["AAA"]}, "pair must be an array of two instrument IDs, got ('AAA',)"),
        (
            {"pair": ["AAA", "BBB", "CCC"]},
            "pair must be an array of two instrument IDs, got ('AAA', 'BBB', 'CCC')",
        ),
        ({"pair": "AAA"}, "pair must be an array of two instrument IDs, got 'AAA'"),
        (
            {"pair": ["AAA", "AAA"]},
            "pair must hold two distinct instrument IDs, got ('AAA', 'AAA')",
        ),
        # `z_reversal` (#304), appended so that no other index-based test ID shifts.
        (
            {"entry_conditions": [Z_THRESHOLD, Z_REVERSAL | {"min_decline": "-0.1"}]},
            "entry_conditions[1]: min_decline must be >= 0, got '-0.1'",
        ),
        (
            {"entry_conditions": [Z_THRESHOLD, Z_REVERSAL | {"min_decline": 0.5}]},
            "entry_conditions[1]: min_decline must be a Decimal or a str, got 0.5",
        ),
        (
            {"entry_conditions": [Z_THRESHOLD, {"kind": "z_reversal"}]},
            "entry_conditions[1]: parameters must be exactly ['kind', 'min_decline'], got ['kind']",
        ),
        (
            {"entry_conditions": [Z_THRESHOLD, Z_REVERSAL, Z_REVERSAL]},
            "entry_conditions[2]: a second condition of kind 'z_reversal'",
        ),
        (
            {"entry_conditions": [Z_REVERSAL]},
            "entry_conditions needs one condition of kind 'z_threshold'",
        ),
    ],
)
def test_invalid_parameters_fail_before_the_run_id(
    data_root: Path, changes: dict[str, Any], message: str
) -> None:
    snapshot_id = snapshot(data_root, PATH_C)
    with pytest.raises(
        RunConfigError,
        match=f"^{re.escape(f'invalid parameters for {PAIRS_TRADING!r}: {message}')}$",
    ):
        run(config(snapshot_id, day(4), day(6), day(10), params(**changes)), data_root=data_root)
    assert run_leaves_nothing(data_root)


# Test 7 of #193: each refusal of an exit spec, before the run ID.
TIME_STOP_KEYS: Final = "parameters must be exactly ['cooldown', 'kind', 'sessions']"
WITHOUT_KIND: Final = {"sessions": 5, "cooldown": "none"}


@pytest.mark.parametrize(
    ("exits", "message"),
    [
        ("time_stop", "exits must be an array of exit specs, got 'time_stop'"),
        ([3], "exits[0]: an exit spec must be a table, got 3"),
        (
            [time_stop(5, "none", kind="stop_loss")],
            "exits[0]: kind must be one of ['time_stop'], got 'stop_loss'",
        ),
        ([WITHOUT_KIND], "exits[0]: kind must be one of ['time_stop'], got None"),
        (
            [{"kind": "time_stop", "sessions": 5}],
            f"exits[0]: {TIME_STOP_KEYS}, got ['kind', 'sessions']",
        ),
        (
            [time_stop(5, "none", days=5)],
            f"exits[0]: {TIME_STOP_KEYS}, got ['cooldown', 'days', 'kind', 'sessions']",
        ),
        ([time_stop("5", "none")], "exits[0]: sessions must be an int, got '5'"),
        ([time_stop(0, "none")], "exits[0]: sessions must be >= 1, got 0"),
        (
            [time_stop(5, "never")],
            "exits[0]: cooldown must be one of ['none', 'until_refit'], got 'never'",
        ),
        (
            [time_stop(5, "none"), time_stop(10, "until_refit")],
            "exits[1]: a second spec of kind 'time_stop'",
        ),
    ],
)
def test_invalid_exits_fail_before_the_run_id(data_root: Path, exits: Any, message: str) -> None:
    snapshot_id = snapshot(data_root, PATH_C)
    with pytest.raises(
        RunConfigError,
        match=f"^{re.escape(f'invalid parameters for {PAIRS_TRADING!r}: {message}')}$",
    ):
        run(config(snapshot_id, day(4), day(6), day(10), params(exits=exits)), data_root=data_root)
    assert run_leaves_nothing(data_root)


PARAMETER_KEYS: Final = (
    "parameters must be exactly ['entry_conditions', 'exit_z', 'exits', 'hedge', 'pair', 'z_score']"
)


@pytest.mark.parametrize(
    ("strategy_params", "got"),
    [
        # A group is required: no default group (test 4 of #213).
        (
            {k: v for k, v in params().items() if k != "z_score"},
            "['entry_conditions', 'exit_z', 'exits', 'hedge', 'pair']",
        ),
        # `exits` is required: an empty array is an explicit value, not a default (D3 on
        # #189).
        (
            {k: v for k, v in params().items() if k != "exits"},
            "['entry_conditions', 'exit_z', 'hedge', 'pair', 'z_score']",
        ),
        # A flat key of the former form beside the groups.
        (
            params(lookback=4),
            "['entry_conditions', 'exit_z', 'exits', 'hedge', 'lookback', 'pair', 'z_score']",
        ),
    ],
)
def test_parameters_other_than_exactly_the_keys_fail_before_the_run_id(
    data_root: Path, strategy_params: dict[str, Any], got: str
) -> None:
    snapshot_id = snapshot(data_root, PATH_C)
    message = f"{PARAMETER_KEYS}, got {got}"
    with pytest.raises(
        RunConfigError,
        match=f"^{re.escape(f'invalid parameters for {PAIRS_TRADING!r}: {message}')}$",
    ):
        run(config(snapshot_id, day(4), day(6), day(10), strategy_params), data_root=data_root)
    assert run_leaves_nothing(data_root)


def test_a_pair_instrument_outside_the_universe_fails_the_run(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, PATH_C)
    assert_fails_without_run_result(
        config(snapshot_id, day(4), day(6), day(10), params(pair=["BBB", "CCC"])),
        data_root,
        RunError,
        re.escape("the strategy requires instruments not in the universe: CCC"),
    )


# --- Trace kinds (#226; D3, D12 on #220) --------------------------------------------------
#
# Four fixtures run once with the trace selection TRACE; every case of the trace kinds
# occurs in one of them (D6 on #226):
# - "path A" (scenario A): the refit of 03-13 inside the holding period of pair-1 gives
#   β 0.45, mean 1.133, sd sqrt(103/1500000); under it 03-16 (2.5958, 3.2) has
#   z = (2.5958 - 1.44 - 1.133) / 0.0082865 = +2.7515 >= entry_z: short, blocked by the
#   active intent, whose own z there is (2.5958 - 1.6 - 1) / 0.0141421 = -0.2970, the
#   z-score exit. An entry z under the intent's fit gives -0.297 and no side.
# - "path B" (scenario B, missing bars): the refits of 03-05 and 03-13 are invalid (3
#   valid sessions < 4), so the fit of 03-06 is the current one from 03-06 to 03-20; a
#   fit session taken from the last refit call gives 03-13 from 03-13 on.
# - "cooldown" (time stop test 3, "invalid refit", `until_refit`): pair-1 opens on 03-10
#   and is stopped on 03-11; LOW on 03-12, 03-13 and 03-16 has z -2.121 under the fit of
#   03-06, which the invalid refit of 03-13 keeps: long, blocked by the cooldown; the
#   valid refit of 03-20 lifts it and LOW opens pair-2 on 03-23.
# - "unwind" (scenario E, test 3): AAA's open of pair-1 expires on 03-11, where z is
#   (2.57 - 1.6 - 1) / 0.0141421 = -2.121: long, blocked by the unwind, no exit z-score.
# The levels are the log closes of the paths (no dividends); a session with one leg's close
# missing is invalid for the pair, so both legs' levels are None there.

TRACE: Final = frozenset({"fit", "levels", "signal"})


@dataclass(frozen=True, slots=True)
class Traced:
    """A run's result tables and its stored trace kinds, by kind, rows in emission order."""

    tables: ResultTables
    trace: dict[str, tuple[dict[str, object], ...]]


def traced(data_root: Path, run_config: RunConfig, kinds: frozenset[str] = TRACE) -> Traced:
    run_dir = run(run_config, data_root=data_root, trace=kinds).run_dir
    (strategy_id,) = (s.id for s in run_config.strategies)
    return Traced(
        read_run_result(run_dir).tables,
        {k: read_trace(run_dir, strategy_id, k).rows for k in kinds},
    )


PATH_UNWIND: Final = with_days(Day(day(11), "2.57", NullOpen("3.2")), Day(day(12), "2.42", "2.9"))
TRACED_RUNS: Final = {
    "path A": (PATH_A, day(16), params()),
    "path B": (PATH_B, day(20), params(hedge=hedge(lookback=5, min_observations=4))),
    "cooldown": (COOLDOWN_PATHS["invalid refit"], day(23), with_time_stop(1, "until_refit")),
    "unwind": (PATH_UNWIND, day(12), params()),
}


@pytest.fixture(scope="module")
def traced_runs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Traced]:
    runs = {}
    for name, (path, period_end, strategy_params) in TRACED_RUNS.items():
        data_root = tmp_path_factory.mktemp("traced") / "data"
        snapshot_id = snapshot(data_root, path)
        runs[name] = traced(
            data_root, config(snapshot_id, day(2), day(5), period_end, strategy_params)
        )
    return runs


def row_at(rows: tuple[dict[str, object], ...], session: Session) -> dict[str, object]:
    (row,) = [r for r in rows if r["session"] == session]
    return row


def assert_actions_follow_the_audit_trail(traced: Traced) -> None:
    """`signal.action` is the lifecycle of the audit record of its session, else `none`."""
    lifecycles: dict[object, str] = {
        r.session: r.lifecycle.value for r in traced.tables.audit_records
    }
    rows = traced.trace["signal"]
    assert [(r["session"], r["action"]) for r in rows] == [
        (r["session"], lifecycles.get(r["session"], "none")) for r in rows
    ]


# (session, fit_session, side, blocked, action, intent_id) of every decision.
type SignalRow = tuple[Session, Session | None, str | None, str | None, str, str | None]

P1, P2 = "pair-1", "pair-2"
LONG, SHORT = "long", "short"
SIGNAL_ROWS: Final[dict[str, list[SignalRow]]] = {
    "path A": [
        (day(5), day(5), None, None, "none", None),
        (day(6), day(6), None, None, "none", None),
        (day(9), day(6), None, None, "none", None),
        (day(10), day(6), LONG, None, "open", P1),
        (day(11), day(6), None, None, "none", P1),
        (day(12), day(6), None, None, "none", P1),
        (day(13), day(13), None, None, "none", P1),
        (day(16), day(13), SHORT, "active_intent", "close", P1),
    ],
    "path B": [
        (day(5), None, None, None, "none", None),
        (day(6), day(6), None, None, "none", None),
        (day(9), day(6), None, None, "none", None),
        (day(10), day(6), None, None, "none", None),
        (day(11), day(6), None, None, "none", None),
        (day(12), day(6), None, None, "none", None),
        (day(13), day(6), None, None, "none", None),
        (day(16), day(6), LONG, None, "open", P1),
        (day(17), day(6), None, None, "none", P1),
        (day(18), day(6), None, None, "none", P1),
        (day(19), day(6), None, None, "close", P1),
        (day(20), day(6), None, None, "none", None),
    ],
    "cooldown": [
        (day(5), day(5), None, None, "none", None),
        (day(6), day(6), None, None, "none", None),
        (day(9), day(6), None, None, "none", None),
        (day(10), day(6), LONG, None, "open", P1),
        (day(11), day(6), LONG, "active_intent", "close", P1),
        (day(12), day(6), LONG, "cooldown", "none", None),
        (day(13), day(6), LONG, "cooldown", "none", None),
        (day(16), day(6), LONG, "cooldown", "none", None),
        (day(17), day(6), None, None, "none", None),
        (day(18), day(6), None, None, "none", None),
        (day(19), day(6), None, None, "none", None),
        (day(20), day(20), None, None, "none", None),
        (day(23), day(20), LONG, None, "open", P2),
    ],
    "unwind": [
        (day(5), day(5), None, None, "none", None),
        (day(6), day(6), None, None, "none", None),
        (day(9), day(6), None, None, "none", None),
        (day(10), day(6), LONG, None, "open", P1),
        (day(11), day(6), LONG, "unwind", "close", P1),
        (day(12), day(6), LONG, None, "open", P2),
    ],
}


@pytest.mark.parametrize("name", list(SIGNAL_ROWS))
def test_signal_records(traced_runs: dict[str, Traced], name: str) -> None:
    traced = traced_runs[name]
    rows = traced.trace["signal"]
    assert [
        (r["session"], r["fit_session"], r["side"], r["blocked"], r["action"], r["intent_id"])
        for r in rows
    ] == SIGNAL_ROWS[name]
    assert_actions_follow_the_audit_trail(traced)


def test_blocked_is_set_only_where_side_is_set(traced_runs: dict[str, Traced]) -> None:
    rows = [r for traced in traced_runs.values() for r in traced.trace["signal"]]
    assert all(r["side"] is not None for r in rows if r["blocked"] is not None)
    # Positive control: decisions without a side that a reason would block, where a
    # `blocked` set without a signal would show: an active intent (path A, 03-11) and the
    # cooldown before the refit of 03-20 (03-17).
    for name, session in (("path A", day(11)), ("cooldown", day(17))):
        row = row_at(traced_runs[name].trace["signal"], session)
        assert (row["side"], row["action"]) == (None, "none")


def test_a_refit_inside_a_holding_period_blocks_an_entry_by_the_active_intent(
    traced_runs: dict[str, Traced],
) -> None:
    row = row_at(traced_runs["path A"].trace["signal"], day(16))
    sd = math.sqrt(103 / 1500000)
    assert row["fit_session"] == day(13)
    assert row["mean"] == pytest.approx(1.133, rel=REL)
    assert row["standard_deviation"] == pytest.approx(sd, rel=REL)
    assert row["z_score"] == pytest.approx((2.5958 - 0.45 * 3.2 - 1.133) / sd, rel=REL)
    assert (row["side"], row["blocked"]) == (SHORT, "active_intent")
    assert row["exit_z_score"] == pytest.approx(-0.0042 / math.sqrt(0.0002), rel=REL)


def test_a_cooldown_blocks_an_entry_until_the_next_valid_refit(
    traced_runs: dict[str, Traced],
) -> None:
    traced = traced_runs["cooldown"]
    assert closes(traced.tables) == [(P1, day(11), "time_stop")]
    rows = traced.trace["signal"]
    for session in (day(12), day(13), day(16)):
        row = row_at(rows, session)
        assert row["z_score"] == pytest.approx(-0.03 / math.sqrt(0.0002), rel=REL)
        assert (row["side"], row["blocked"], row["action"]) == (LONG, "cooldown", "none")
    row = row_at(rows, day(23))
    assert (row["fit_session"], row["action"], row["intent_id"]) == (day(20), "open", P2)


def test_an_unwind_blocks_an_entry(traced_runs: dict[str, Traced]) -> None:
    row = row_at(traced_runs["unwind"].trace["signal"], day(11))
    assert row["z_score"] == pytest.approx(-0.03 / math.sqrt(0.0002), rel=REL)
    assert (row["side"], row["blocked"], row["action"]) == (LONG, "unwind", "close")
    assert row["exit_z_score"] is None
    assert row["intent_id"] == P1


def test_the_pair_kinds_carry_the_legs_of_the_configured_pair(data_root: Path) -> None:
    """`fit`, `signal` and the entry-condition kind carry `first_leg` and `second_leg` (#319),
    the configured pair in its order, and there is still one `signal` record per decision."""
    snapshot_id = snapshot(data_root, PATH_A)
    kinds = frozenset({"fit", "signal", "z_threshold"})
    result = traced(data_root, config(snapshot_id, day(2), day(5), day(16), params()), kinds)
    for kind in kinds:
        rows = result.trace[kind]
        assert rows
        assert {(r["first_leg"], r["second_leg"]) for r in rows} == {("BBB", "AAA")}
    sessions = [r["session"] for r in result.trace["signal"]]
    assert len(sessions) == len(set(sessions))


def test_a_fit_record_per_refit_call_valid_or_not(traced_runs: dict[str, Traced]) -> None:
    # Path B: refit calls at the first session of the period (03-05) and the last session
    # of each ISO week (03-06, 03-13; 03-20 is the calendar's last session, never picked).
    rows = traced_runs["path B"].trace["fit"]
    assert [(r["session"], r["valid"], r["intent_id"]) for r in rows] == [
        (day(5), False, None),
        (day(6), True, None),
        (day(13), False, None),
    ]
    for row in (rows[0], rows[2]):
        assert (row["hedge_ratio"], row["mean"], row["standard_deviation"]) == (None, None, None)
    assert rows[1]["hedge_ratio"] == pytest.approx(0.4, rel=REL)
    assert rows[1]["mean"] == pytest.approx(1.2, rel=REL)
    assert rows[1]["standard_deviation"] == pytest.approx(math.sqrt(0.0002), rel=REL)


@pytest.mark.parametrize("name", list(TRACED_RUNS))
def test_the_fit_of_each_open_is_its_refit_sessions_fit_record(
    traced_runs: dict[str, Traced], name: str
) -> None:
    traced = traced_runs[name]
    fits = {r["session"]: r for r in traced.trace["fit"]}
    opens = [r.intent_id for r in traced.tables.audit_records if r.lifecycle == OPEN]
    assert opens
    for intent_id in opens:
        parsed = reference(traced.tables, intent_id)
        fit = fits[date.fromisoformat(parsed["refit_session"])]
        assert fit["valid"] is True
        assert fit["hedge_ratio"] == parsed["hedge_ratio"]


def test_two_levels_records_per_decision_first_leg_first(traced_runs: dict[str, Traced]) -> None:
    rows = traced_runs["path B"].trace["levels"]
    expected = []
    for d in PATH_B:
        if d.session < day(5):
            continue
        valid = INVALID not in (d.first, d.second)
        for instrument, cell in ((BBB, d.first), (AAA, d.second)):
            assert isinstance(cell, str)
            level = pytest.approx(float(cell), rel=REL) if valid else None
            expected.append((d.session, None, str(instrument), level))
    assert [(r["session"], r["intent_id"], r["instrument"], r["level"]) for r in rows] == expected
    # The sessions with one leg's close missing: 03-09 (AAA), 03-11 and 03-18 (BBB).
    assert [r["session"] for r in rows if r["level"] is None] == [
        s for s in (day(9), day(11), day(18)) for _ in (BBB, AAA)
    ]


@pytest.mark.parametrize("name", list(TRACED_RUNS))
def test_the_z_score_at_each_open_follows_from_the_levels_and_the_reference(
    traced_runs: dict[str, Traced], name: str
) -> None:
    traced = traced_runs[name]
    levels: dict[tuple[object, object], Any] = {
        (r["session"], r["instrument"]): r["level"] for r in traced.trace["levels"]
    }
    opens = [r for r in traced.trace["signal"] if r["action"] == "open"]
    assert opens
    for row in opens:
        assert isinstance(row["intent_id"], str)
        parsed = reference(traced.tables, row["intent_id"])
        first, second = levels[(row["session"], "BBB")], levels[(row["session"], "AAA")]
        spread = first - parsed["hedge_ratio"] * second
        z = (spread - parsed["mean"]) / parsed["standard_deviation"]
        assert row["z_score"] == pytest.approx(z, rel=REL)
        assert (row["mean"], row["standard_deviation"]) == (
            parsed["mean"],
            parsed["standard_deviation"],
        )


# --- Entry conditions (#297; glossary: Entry condition) ----------------------------------
#
# Path C with `entry_z` 2, `exit_z` 0.5, the refit of 03-06 (hedge window 03-04 to 03-06:
# β 0.6, mean 0.9, sd sqrt(0.000175) = 0.0132288). The decisions with an entry z-score:
# 03-06 s = 2.885 - 0.6 * 3.3 = 0.905, z = +0.378; 03-09 z = -2.268, which opens pair-1;
# 03-10 s = 2.75 - 0.6 * 3.1 = 0.89, z = -0.756, with pair-1 active.
Z_THRESHOLD_ROWS: Final = [
    (day(6), None, pytest.approx(0.378, abs=1e-3), False),
    (day(9), "pair-1", pytest.approx(-2.268, abs=1e-3), True),
    (day(10), "pair-1", pytest.approx(-0.756, abs=1e-3), False),
]


def test_z_threshold_records_every_decision_with_an_entry_z_score(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, PATH_C)
    kinds = frozenset({"signal", "z_threshold"})
    result = traced(data_root, config(snapshot_id, day(4), day(6), day(10), params()), kinds)

    rows = result.trace["z_threshold"]
    assert [(r["session"], r["intent_id"], r["z_score"], r["passed"]) for r in rows] == (
        Z_THRESHOLD_ROWS
    )
    # The fit ID is that of the current `hedge` fit; entry_z is the configured one.
    assert {(r["fit_id"], r["entry_z"]) for r in rows} == {("hedge-2026-03-06", 2.0)}
    # The entry rule fires where the condition passes, on the side of the z-score's sign.
    signals = {r["session"]: r for r in result.trace["signal"]}
    assert [signals[r["session"]]["side"] for r in rows] == [None, "long", None]
    assert [signals[r["session"]]["z_score"] for r in rows] == [r["z_score"] for r in rows]
    assert records(result.tables) == [("pair-1", day(9), OPEN, PASSED)]


def test_a_z_score_exactly_at_entry_z_passes(data_root: Path) -> None:
    # `entry_z <= |z|`: with entry_z exactly the decision's own |z| (the float's exact
    # decimal) the condition passes (control for `<`), and a threshold just above it does not.
    snapshot_id = snapshot(data_root, PATH_C)
    kinds = frozenset({"z_threshold"})
    first = traced(data_root, config(snapshot_id, day(4), day(6), day(10), params()), kinds)
    z = first.trace["z_threshold"][1]["z_score"]
    assert isinstance(z, float)
    at = traced(
        data_root,
        config(snapshot_id, day(4), day(6), day(10), params(entry_z=str(Decimal(abs(z))))),
        kinds,
    )
    above = traced(
        data_root,
        config(
            snapshot_id, day(4), day(6), day(10), params(entry_z=str(Decimal(abs(z) * 1.0000001)))
        ),
        kinds,
    )
    assert [r["passed"] for r in at.trace["z_threshold"]][1] is True
    assert [r["passed"] for r in above.trace["z_threshold"]][1] is False


# --- The cost filter (#297; D1, D3 on #297) --------------------------------------------
#
# Path "cost": Scenario A up to 03-10 (the open decision, z -2.404 under the fit of 03-06:
# β 0.5000000000000008, mean 0.9999999999999974, sd 0.014142135623731015), then AAA at the
# literal close 22.5 on 03-11, 03-12, 03-13 and 03-16, and BBB at the log close
# s + 0.5 ln 22.5 with s = 0.98, 0.99, 0.996; on 03-16 BBB's log close is chosen so that the
# spread equals the mean of the 03-13 fit (z = 0): nothing opens there. The expected values
# come from the independent scratch script of the plan of #297 (numpy and decimal only).
# Costs: IbkrFixed (0.005 a share, 1.00 minimum, 1 % cap, SEC 0.0000278, TAF 0.000166 up to
# 8.30, CAT 0.000035), 2 bps slippage, borrow 3.2 % ACT/360; EqualSize 10000.
#
# The estimate at 03-10 sizes at the closes 12.378982 (BBB) and 22.197951 (AAA): 538 and
# -150 shares, gross 9989.584966; commission 7.83, slippage 3.996176, borrow
# 150 * 22.197951 * 0.032 * 10 / 360 = 2.96, cost 14.786176; the gain is
# 9989.584966 * 0.034 / 1.5 = 226.4306, so the ratio is 15.3137.
LN_AAA: Final = math.log(22.5)
PATH_COST: Final = (
    *PATH_A[:7],
    Day(day(11), repr(0.98 + 0.5 * LN_AAA), 22.5),
    Day(day(12), repr(0.99 + 0.5 * LN_AAA), 22.5),
    Day(day(13), repr(0.996 + 0.5 * LN_AAA), 22.5),
    Day(day(16), "2.5454243212718533", 22.5),
)
COST_PARAMS: Final = {
    "per_share": "0.005",
    "min_per_order": "1.00",
    "max_pct_of_trade_value": "0.01",
    "sec_fee_rate_on_sale_value": "0.0000278",
    "taf_rate_per_share_sold": "0.000166",
    "taf_max_per_trade": "8.30",
    "cat_rate_per_share": "0.000035",
}
COST_TRACE: Final = frozenset({"signal", "z_threshold", "cost_filter"})


def cost_filter_params(ratio: str, **changes: Any) -> dict[str, Any]:
    """A `z_threshold` 2 and a `cost_filter` with `ratio` and 10 expected holding days."""
    conditions = [
        {"kind": "z_threshold", "entry_z": "2"},
        {"kind": "cost_filter", "min_gain_cost_ratio": ratio, "expected_holding_days": 10},
    ]
    return params(entry_conditions=conditions, **changes)


def cost_config(
    snapshot_id: str, strategy_params: dict[str, Any], costs: bool = True, **changes: Any
) -> RunConfig:
    run_config = config(snapshot_id, day(2), day(5), day(16), strategy_params)
    if costs:
        run_config = replace(
            run_config,
            commission=ComponentConfig("windtunnel.components.commission:IbkrFixed", COST_PARAMS),
            slippage=ComponentConfig(
                "windtunnel.components.slippage:FixedBpsSlippage", {"bps": "2"}
            ),
            borrow=ComponentConfig(
                "windtunnel.components.borrow:FlatBorrow",
                {"borrow_rate_annual": "0.032", "day_count": "ACT/360"},
            ),
        )
    return replace(run_config, **changes)


def cost_run(data_root: Path, strategy_params: dict[str, Any], costs: bool = True) -> Traced:
    snapshot_id = snapshot(data_root, PATH_COST)
    return traced(data_root, cost_config(snapshot_id, strategy_params, costs), COST_TRACE)


def test_the_cost_filter_record_at_the_open_and_after_a_refit(data_root: Path) -> None:
    result = cost_run(data_root, cost_filter_params("15.3"))

    cost = row_at(result.trace["cost_filter"], day(10))
    assert cost["fit_id"] == "hedge-2026-03-06"
    assert cost["expected_gain"] == pytest.approx(226.43059256266602, rel=1e-9)
    assert cost["expected_cost"] == 14.786176
    assert cost["gain_cost_ratio"] == pytest.approx(15.313668156166004, rel=1e-9)
    assert cost["unsizable_reason"] is None
    assert cost["passed"] is True
    threshold = row_at(result.trace["z_threshold"], day(10))
    assert threshold["z_score"] == pytest.approx(-2.404163056034245, rel=1e-9)
    assert (threshold["entry_z"], threshold["passed"]) == (2.0, True)
    # The refit of 03-13 happens while pair-1 is active: the conditions read the current fit.
    for kind in ("cost_filter", "z_threshold"):
        assert row_at(result.trace[kind], day(13))["fit_id"] == "hedge-2026-03-13"
    assert records(result.tables)[:2] == [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(13), CLOSE, PASSED),
    ]
    assert closes(result.tables) == [("pair-1", day(13), "z_score_exit")]


def test_the_cost_filter_blocks_an_entry_that_z_threshold_passes(data_root: Path) -> None:
    # Test 3 is the positive control: the ratio 15.3137 passes at 15.3 and fails at 15.32.
    result = cost_run(data_root, cost_filter_params("15.32"))

    assert records(result.tables) == []
    cost = row_at(result.trace["cost_filter"], day(10))
    assert cost["passed"] is False
    assert cost["expected_cost"] == 14.786176
    assert cost["gain_cost_ratio"] == pytest.approx(15.313668156166004, rel=1e-9)
    assert row_at(result.trace["z_threshold"], day(10))["passed"] is True
    assert row_at(result.trace["signal"], day(10))["side"] is None


def test_every_condition_is_recorded_whether_or_not_another_passed(data_root: Path) -> None:
    # 03-09: z -1.838 fails the `z_threshold`; the `cost_filter` is still evaluated.
    result = cost_run(data_root, cost_filter_params("15.3"))

    assert row_at(result.trace["z_threshold"], day(9))["passed"] is False
    cost = row_at(result.trace["cost_filter"], day(9))
    assert cost["expected_gain"] is not None
    assert cost["expected_cost"] is not None
    assert cost["gain_cost_ratio"] is not None


def test_an_unsizable_estimate_fails_the_condition_and_records_the_reason(
    data_root: Path,
) -> None:
    # gross_notional 15: BBB 15 * 1 / 1.5 / 12.38 rounds to zero shares.
    snapshot_id = snapshot(data_root, PATH_COST)
    portfolio_construction = ComponentConfig(
        "windtunnel.components.portfolio_construction:EqualSize", {"gross_notional": "15"}
    )
    result = traced(
        data_root,
        cost_config(
            snapshot_id,
            cost_filter_params("15.3"),
            portfolio_construction=portfolio_construction,
        ),
        COST_TRACE,
    )

    assert records(result.tables) == []
    cost = row_at(result.trace["cost_filter"], day(10))
    assert cost["passed"] is False
    assert cost["unsizable_reason"] == "BBB rounds to zero shares"
    assert (cost["expected_gain"], cost["expected_cost"], cost["gain_cost_ratio"]) == (
        None,
        None,
        None,
    )
    # Positive control: without the filter the `open` is decided and rejected as unsizable.
    control = traced(
        data_root,
        cost_config(snapshot_id, params(), portfolio_construction=portfolio_construction),
        frozenset({"z_threshold"}),
    )
    assert [r[:3] for r in records(control.tables)] == [("pair-1", day(10), OPEN)]
    assert records(control.tables)[0][3] is FateKind.REJECTED_UNSIZABLE
    assert [r.reason for r in control.tables.audit_records] == ["BBB rounds to zero shares"]


def test_a_zero_cost_run_passes_iff_the_gain_is_positive(data_root: Path) -> None:
    result = cost_run(data_root, cost_filter_params("1.5"), costs=False)

    rows = result.trace["cost_filter"]
    assert rows
    assert {r["expected_cost"] for r in rows} == {0.0}
    assert {r["gain_cost_ratio"] for r in rows} == {None}
    assert row_at(rows, day(10))["passed"] is True
    # 03-16: the spread equals the mean of the fit in force, so the gain is exactly 0 and
    # `0 < 0` fails (a pass rule `<=` would pass).
    last = row_at(rows, day(16))
    assert last["expected_gain"] == 0.0
    assert last["passed"] is False


# --- The estimate's portfolio view and call pattern (#297; D1) -----------------------------
#
# `ViewDependentSize` sizes at N = 10000 on an empty portfolio view and an empty intent book,
# and at 5000 once the view holds a position or the intent book a filled leg. pair-1 opens on
# 03-10 and fills on 03-11, so on 03-11 the real view and the real intent book hold it while
# the conditions are still evaluated: the estimate must still size against the empty portfolio
# and the empty intent book (527 and -148 shares at the 03-11 closes, gross 9990.555902, cost
# 14.686512, gain 133.20741202666596, ratio 9.070050943795637); sized against the real view or
# the real book it would give 5000 (cost 8.325728, gain 66.51944850666632, ratio
# 7.989625472591264).
def view_dependent(mode: str) -> ComponentConfig:
    return ComponentConfig(
        "tests.components.view_dependent_size:ViewDependentSize",
        {"gross_notional": "10000", "estimate_calls": mode},
    )


def test_the_estimate_sizes_against_an_empty_portfolio_at_most_once_per_decision(
    data_root: Path,
) -> None:
    snapshot_id = snapshot(data_root, PATH_COST)
    result = traced(
        data_root,
        cost_config(
            snapshot_id,
            cost_filter_params("15.3"),
            portfolio_construction=view_dependent("at_most_one_per_session"),
        ),
        COST_TRACE,
    )

    # Positive control: the decision's own sizing saw the empty view; pair-1 opens on 03-10
    # and is filled on 03-11.
    assert records(result.tables)[0] == ("pair-1", day(10), OPEN, PASSED)
    assert sorted(f.quantity for f in result.tables.fills[:2]) == [-150, 538]
    assert row_at(result.trace["cost_filter"], day(10))["expected_cost"] == 14.786176
    cost = row_at(result.trace["cost_filter"], day(11))
    assert cost["expected_cost"] == 14.686512
    assert cost["expected_gain"] == pytest.approx(133.20741202666596, rel=1e-9)
    assert cost["gain_cost_ratio"] == pytest.approx(9.070050943795637, rel=1e-9)


def test_no_estimate_is_computed_when_no_cost_filter_asks_for_one(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, PATH_COST)
    result = traced(
        data_root,
        cost_config(
            snapshot_id,
            params(),
            portfolio_construction=view_dependent("forbidden"),
        ),
        frozenset({"z_threshold"}),
    )

    assert records(result.tables)[0] == ("pair-1", day(10), OPEN, PASSED)


def test_the_guard_of_view_dependent_size_raises_on_an_estimate_call() -> None:
    # Positive control of the two tests above: the component does raise on the placeholder.
    from tests.components.view_dependent_size import ViewDependentSize

    component = ViewDependentSize({"gross_notional": "10000", "estimate_calls": "forbidden"})
    intent = OpenIntent(COST_ESTIMATE_INTENT_ID, (), 1.0, None)
    with pytest.raises(RuntimeError, match="forbidden"):
        component.size({("pairs", COST_ESTIMATE_INTENT_ID): intent}, None, None, None)  # type: ignore[arg-type]  # guard fires first


def test_view_dependent_size_halves_on_a_filled_leg_in_the_intent_book(tmp_path: Path) -> None:
    # Positive control of the intent-book branch on which the estimate test above now also
    # rests (#113). AAA closes at 10 on both sessions: EqualSize(10000) sizes 10000 / 10 =
    # 1000 shares, EqualSize(5000) 5000 / 10 = 500; the portfolio view stays empty.
    from tests.components.view_dependent_size import ViewDependentSize
    from tests.synthetic_paths import constant
    from windtunnel.engine import data_view, load_market_data
    from windtunnel.kernel import PortfolioView
    from windtunnel.snapshot import read_snapshot
    from windtunnel.strategy_interface import (
        IntentBookEntry,
        IntentBookLeg,
        IntentPnl,
        IntentStatus,
    )

    sessions = (day(2), day(3))
    store = tmp_path / "snapshots"
    snapshot = read_snapshot(
        store, build_snapshot(store, sessions, constant("AAA", sessions, 10.0))
    )
    view = data_view(
        load_market_data(snapshot, (AAA,), history_start=day(2), period_end=day(3)), day(3)
    )
    component = ViewDependentSize({"gross_notional": "10000", "estimate_calls": "forbidden"})
    key = (STRATEGY_ID, "x")
    intents = {key: OpenIntent("x", (Leg(AAA, 1.0),), 1.0, None)}
    portfolio = PortfolioView(cash=Decimal("100000"), positions={})

    def filled_book(quantity: int) -> dict[str, IntentBookEntry]:
        leg = IntentBookLeg(
            AAA, 1.0, quantity, Decimal("10.000000"), Decimal("0.00"), Decimal("0.00")
        )
        return {
            "held": IntentBookEntry(
                "held",
                None,
                IntentStatus.ACTIVE,
                day(2),
                1.0,
                (leg,),
                IntentPnl(Decimal("0.00"), False),
            )
        }

    def sized(books: dict[str, dict[str, IntentBookEntry]]) -> dict[Instrument, int]:
        result = component.size(intents, view, portfolio, books)[key]
        assert isinstance(result, Target)
        return dict(result.quantities)

    assert sized({STRATEGY_ID: {}}) == {AAA: 1000}
    assert sized({STRATEGY_ID: filled_book(10)}) == {AAA: 500}
    # A held entry with no filled quantity (an expired intent) does not halve.
    assert sized({STRATEGY_ID: filled_book(0)}) == {AAA: 1000}


def test_the_declared_trace_kinds_follow_the_configured_conditions(data_root: Path) -> None:
    snapshot_id = snapshot(data_root, PATH_COST)
    without = cost_config(snapshot_id, params())
    with pytest.raises(
        RunError, match="trace selects kinds no component of the run declares: cost_filter"
    ):
        run(without, data_root=data_root, trace=frozenset({"cost_filter"}))
    # Positive control: the same selection runs once the condition is configured.
    with_filter = cost_config(snapshot_id, cost_filter_params("15.3"))
    assert run(with_filter, data_root=data_root, trace=frozenset({"cost_filter"}))


# --- Consistency: the estimate and the booked cost (#297; D7) ------------------------------
#
# pair-1 of the cost path is filled on 03-11 and closed on 03-16, 5 calendar days. The short
# leg's mark is the constant 22.5 over the holding period and the daily borrow is exactly
# 0.30 (150 * 22.5 * 0.032 / 360), so the single-call borrow of `round_trip_cost` equals the
# per-interval booking (its documented limit). Recomputing `round_trip_cost` from the
# realized fills' reference prices, quantities and holding must equal, field by field, the
# booked commission lines (7.83), the booked borrow lines (1.50) and the slippage in the fills
# (4.081964; slippage is no cost line, so it is compared with the fills, not with a line).
def test_the_round_trip_cost_of_the_realized_fills_equals_the_booked_cost(
    data_root: Path,
) -> None:
    snapshot_id = snapshot(data_root, PATH_COST)
    run_config = cost_config(snapshot_id, cost_filter_params("15.3"))
    result = traced(data_root, run_config, COST_TRACE)
    assert records(result.tables)[:2] == [
        ("pair-1", day(10), OPEN, PASSED),
        ("pair-1", day(13), CLOSE, PASSED),
    ]
    fills = result.tables.fills
    assert [f.session for f in fills] == [day(11), day(11), day(16), day(16)]
    entry, exit_ = fills[:2], fills[2:]
    assert {f.instrument: f.quantity for f in exit_} == {f.instrument: -f.quantity for f in entry}
    reference_exit = {f.instrument: f.reference_price for f in exit_}
    legs = [
        RoundTripLeg(f.quantity, f.reference_price, reference_exit[f.instrument]) for f in entry
    ]
    holding_days = (exit_[0].session - entry[0].session).days
    assert holding_days == 5

    recomputed = round_trip_cost(
        IbkrFixed(COST_PARAMS),
        FixedBpsSlippage({"bps": "2"}),
        FlatBorrow({"borrow_rate_annual": "0.032", "day_count": "ACT/360"}),
        legs,
        holding_days,
    )

    lines = result.tables.cost_lines
    booked_commission = sum((c.amount for c in lines if c.kind is not CostKind.BORROW), Decimal(0))
    booked_borrow = sum((c.amount for c in lines if c.kind is CostKind.BORROW), Decimal(0))
    in_fills = sum(
        (abs(f.quantity) * abs(f.fill_price - f.reference_price) for f in fills), Decimal(0)
    )
    assert recomputed.commission == booked_commission == Decimal("7.83")
    assert recomputed.borrow == booked_borrow == Decimal("1.50")
    assert recomputed.slippage == in_fills == Decimal("4.081964")
    # The estimate at the open's decision: the same function at the decision closes and 10 days.
    closes = {BBB: Decimal("12.378982"), AAA: Decimal("22.197951")}
    estimate = round_trip_cost(
        IbkrFixed(COST_PARAMS),
        FixedBpsSlippage({"bps": "2"}),
        FlatBorrow({"borrow_rate_annual": "0.032", "day_count": "ACT/360"}),
        [RoundTripLeg(538, closes[BBB], closes[BBB]), RoundTripLeg(-150, closes[AAA], closes[AAA])],
        10,
    )
    assert row_at(result.trace["cost_filter"], day(10))["expected_cost"] == float(estimate.total)
    assert estimate.total == Decimal("14.786176")


# --- The entry condition z_reversal (#304; D1 to D5 on #304) -------------------------------
#
# Expected values come from the independent scratch script of the plan of #304 (numpy and
# decimal only). `decline = sign(z) * (z_prev - z)`, z_prev the previous calendar session's
# z-score under the current fit (D11 on #304: toward the mean on the side being opened, a
# crossing of the mean fails). Path A, fit of 03-06 (frozen): z on 03-05 (fit of 03-05) -1.414
# after +0.707 (a crossing), 03-06 0, 03-09 -1.838, 03-10 -2.404, 03-11 -1.414, 03-12 -0.707;
# the refit of 03-13 applies to 03-12 as well: its z there is 0.2414. With entry_z 1.4 and
# min_decline 0 the open is on 03-11, the first decision where z moves toward the mean while
# |z| is at least entry_z. Decisions whose z-score is zero up to rounding (path A 03-06, path B
# 03-06, 03-13, 03-20) decide by the sign of the rounding: their `passed` is not asserted by
# value, only that it follows the recorded decline.
REVERSAL_KINDS: Final = frozenset({"signal", "z_threshold", "z_reversal"})


def reversal_params(entry_z: str, min_decline: str = "0", **changes: Any) -> dict[str, Any]:
    return params(
        entry_conditions=[
            {"kind": "z_threshold", "entry_z": entry_z},
            {"kind": "z_reversal", "min_decline": min_decline},
        ],
        **changes,
    )


def reversal_run(
    data_root: Path,
    path: tuple[Day, ...],
    period_end: Session,
    strategy_params: dict[str, Any],
    period_start: Session | None = None,
) -> Traced:
    snapshot_id = snapshot(data_root, path)
    return traced(
        data_root,
        config(snapshot_id, day(2), period_start or day(5), period_end, strategy_params),
        REVERSAL_KINDS,
    )


def reversal_rows(result: Traced) -> list[dict[str, object]]:
    return [dict(r) for r in result.trace["z_reversal"]]


def assert_reversal_row(
    row: dict[str, object],
    previous: float | None,
    decline: float | None,
    passed: bool | None,
    fit_id: str | None = None,
) -> None:
    """One `z_reversal` row (min_decline 0). `passed` None marks a decision whose z-score is
    zero up to rounding: the sign of that residue decides the side of the decline, so the
    decline is checked against the recorded floats and `passed` against the recorded decline,
    not against a value that depends on the platform."""
    if previous is None:
        assert row["previous_z_score"] is None
    else:
        assert row["previous_z_score"] == pytest.approx(previous, rel=REL, abs=1e-9)
    if passed is None:
        z, recorded_previous, recorded = row["z_score"], row["previous_z_score"], row["decline"]
        assert isinstance(z, float)
        assert isinstance(recorded_previous, float)
        assert isinstance(recorded, float)
        assert abs(z) < 1e-9
        assert recorded == ((z > 0) - (z < 0)) * (recorded_previous - z)
        assert row["passed"] is (recorded > 0)
    else:
        if decline is None:
            assert row["decline"] is None
        else:
            assert row["decline"] == pytest.approx(decline, rel=REL, abs=1e-9)
        assert row["passed"] is passed
    if fit_id is not None:
        assert row["fit_id"] == fit_id


PATH_A_ROWS: Final = (
    # A crossing of the mean (+0.707 to -1.414): decline sign(z) * (z_prev - z) = -2.121.
    (day(5), "hedge-2026-03-05", 0.7071067811865422, -2.121320343559635, False),
    (day(6), "hedge-2026-03-06", -1.4142135623730978, 1.41421356237309, None),
    (day(9), "hedge-2026-03-06", 0.0, -1.8384776310850168, False),
    (day(10), "hedge-2026-03-06", -1.8384776310850246, -0.5656854249492203, False),
    (day(11), "hedge-2026-03-06", -2.404163056034245, 0.9899494936611628, True),
    (day(12), "hedge-2026-03-06", -1.414213562373082, 0.7071067811865607, True),
    (day(13), "hedge-2026-03-13", 0.24135539601273945, -0.12067769800638314, False),
    (day(16), "hedge-2026-03-13", 0.3620330940191226, -2.389418420526096, False),
)


def test_z_reversal_waits_for_z_to_move_toward_the_mean(data_root: Path) -> None:
    # Positive control: `z_threshold` alone opens on 03-05, where |z| 1.414 rises from 0.707.
    control = tables_of(
        data_root,
        config(snapshot(data_root, PATH_A), day(2), day(5), day(16), params(entry_z="1.4")),
    )
    assert records(control)[0] == ("pair-1", day(5), OPEN, PASSED)

    result = reversal_run(data_root / "r", PATH_A, day(16), reversal_params("1.4"))
    assert records(result.tables) == [
        ("pair-1", day(11), OPEN, PASSED),
        ("pair-1", day(16), CLOSE, PASSED),
    ]
    rows = reversal_rows(result)
    assert [r["session"] for r in rows] == [session for session, *_ in PATH_A_ROWS]
    for row, (_, fit_id, previous, decline, passed) in zip(rows, PATH_A_ROWS, strict=True):
        assert_reversal_row(row, previous, decline, passed, fit_id)
        assert row["min_decline"] == 0.0
    # The intent ID of the record is the new intent's on the open, None before it.
    assert [r["intent_id"] for r in rows] == [None] * 4 + ["pair-1"] * 4
    # Each record's z-score is the `signal` record's of the same session.
    signals = {r["session"]: r for r in result.trace["signal"]}
    for row in rows:
        assert row["z_score"] == signals[row["session"]]["z_score"]


def test_z_reversal_blocks_an_entry_on_a_z_moving_away_from_the_mean(data_root: Path) -> None:
    # Positive control: `z_threshold` alone opens on 03-10, where |z| 2.404 rises from 1.838.
    control = tables_of(
        data_root,
        config(snapshot(data_root, PATH_A), day(2), day(5), day(16), params()),
    )
    assert records(control)[0] == ("pair-1", day(10), OPEN, PASSED)

    result = reversal_run(data_root / "r", PATH_A, day(16), reversal_params("2"))
    assert records(result.tables) == []
    thresholds = row_at(result.trace["z_threshold"], day(10))
    reversal = row_at(result.trace["z_reversal"], day(10))
    assert thresholds["passed"] is True
    assert reversal["passed"] is False
    assert row_at(result.trace["signal"], day(10))["side"] is None


def test_a_decline_exactly_at_min_decline_fails(data_root: Path) -> None:
    first = reversal_run(data_root / "r0", PATH_A, day(16), reversal_params("1.4"))
    decline = row_at(first.trace["z_reversal"], day(11))["decline"]
    assert isinstance(decline, float)

    at = reversal_run(
        data_root / "r1", PATH_A, day(16), reversal_params("1.4", str(Decimal(decline)))
    )
    row = row_at(at.trace["z_reversal"], day(11))
    assert row["passed"] is False
    assert row["min_decline"] == decline
    assert records(at.tables) == []

    below = Decimal(decline * (1 - 1e-7))
    under = reversal_run(data_root / "r2", PATH_A, day(16), reversal_params("1.4", str(below)))
    assert row_at(under.trace["z_reversal"], day(11))["passed"] is True
    assert row_at(under.trace["z_reversal"], day(11))["min_decline"] == float(below)
    assert records(under.tables)[0] == ("pair-1", day(11), OPEN, PASSED)


def test_the_comparison_with_min_decline_is_exact(data_root: Path) -> None:
    # The threshold is derived from the decline the run itself records (its last bits depend on
    # the platform's libm, so no literal is used): a decimal a quarter of an ulp below the
    # float's exact value, which rounds to that very float. `min_decline < decline` passes
    # exactly (#161); a float comparison would compare two equal floats and fail.
    first = reversal_run(data_root / "r0", PATH_A, day(16), reversal_params("1.4"))
    decline = row_at(first.trace["z_reversal"], day(11))["decline"]
    assert isinstance(decline, float)
    with localcontext() as context:
        context.prec = 100
        below = Decimal(decline) - Decimal(math.ulp(decline)) / 4
    assert below < decline
    assert float(below) == decline
    result = reversal_run(data_root / "r1", PATH_A, day(16), reversal_params("1.4", str(below)))
    row = row_at(result.trace["z_reversal"], day(11))
    assert row["decline"] == decline
    assert row["passed"] is True
    assert records(result.tables) == [
        ("pair-1", day(11), OPEN, PASSED),
        ("pair-1", day(16), CLOSE, PASSED),
    ]


# Path B, hedge 5/4: the fit of 03-06 is the current one to 03-20; the previous calendar
# session has no z-score where it is invalid (03-09, 03-11, 03-18).
PATH_B_ROWS: Final = (
    (day(6), -1.4142135623730847, 1.4142135623730847, None),
    (day(10), None, None, False),
    (day(12), None, None, False),
    (day(13), -0.3535533905932633, 0.3535533905932633, None),
    (day(16), 0.0, -2.474873734152906, False),
    (day(17), -2.474873734152906, 1.0606601717798214, True),
    (day(19), None, None, False),
    (day(20), -0.28284271247461695, 0.28284271247461695, None),
)


def test_z_reversal_fails_without_a_z_score_of_the_previous_session(data_root: Path) -> None:
    result = reversal_run(
        data_root,
        PATH_B,
        day(20),
        reversal_params("2", hedge=hedge(lookback=5, min_observations=4)),
    )
    rows = reversal_rows(result)
    assert [r["session"] for r in rows] == [session for session, *_ in PATH_B_ROWS]
    for row, (_, previous, decline, passed) in zip(rows, PATH_B_ROWS, strict=True):
        assert_reversal_row(row, previous, decline, passed)
    # A missing previous z-score is no missing z-score: the decision's is recorded.
    assert all(isinstance(r["z_score"], float) for r in rows)
    assert {r["fit_id"] for r in rows} == {"hedge-2026-03-06"}


def test_z_reversal_fails_a_crossing_of_the_mean_where_abs_z_fell(data_root: Path) -> None:
    # Rolling path, entry_z 1.1: on 03-17 z crosses the mean (-1.304 to +1.140), |z| fell by
    # 0.164, but the decline sign(z) * (z_prev - z) is -2.444 (D11 on #304): no open. Positive
    # control: with `z_threshold` alone the entry rule fires on 03-17, short (z > 0).
    control = traced(
        data_root / "r0",
        config(
            snapshot(data_root / "r0", PATH_ROLLING),
            day(2),
            day(9),
            day(18),
            params("1.1", z_score=rolling()),
        ),
        frozenset({"signal"}),
    )
    assert row_at(control.trace["signal"], day(17))["side"] == "short"
    result = reversal_run(
        data_root / "r1",
        PATH_ROLLING,
        day(18),
        reversal_params("1.1", z_score=rolling()),
        period_start=day(9),
    )
    assert row_at(result.trace["z_threshold"], day(17))["passed"] is True
    on_17 = row_at(result.trace["z_reversal"], day(17))
    assert on_17["decline"] == pytest.approx(-2.444301264880414, rel=REL)
    assert on_17["passed"] is False
    assert records(result.tables) == []


def test_z_reversal_under_a_rolling_z_score_uses_the_previous_sessions_window(
    data_root: Path,
) -> None:
    result = reversal_run(
        data_root,
        PATH_ROLLING,
        day(18),
        reversal_params("1.5", z_score=rolling()),
        period_start=day(9),
    )
    assert records(result.tables) == []
    expected = (
        (day(10), None, None, False),
        (day(11), 0.8771383957824055, -0.6872360855366713, False),
        (day(12), 1.5643744813190767, -3.8115506641789683, False),
        (day(13), 0.188180907399858, -1.0472254744189058, False),
        (day(16), -0.8590445670190477, -0.44507870537494354, False),
        (day(17), -1.3041232723939913, -2.444301264880414, False),
        (day(18), 1.1401779924864228, 1.0556434744484875, True),
    )
    rows = reversal_rows(result)
    assert [r["session"] for r in rows] == [session for session, *_ in expected]
    for row, (_, previous, decline, passed) in zip(rows, expected, strict=True):
        assert_reversal_row(row, previous, decline, passed)
    assert row_at(result.trace["z_reversal"], day(13))["fit_id"] == "hedge-2026-03-13"
    # Where the previous session's `signal` row is under the same fit, its z-score is the
    # previous z-score of this session.
    signals = {r["session"]: r for r in result.trace["signal"]}
    sessions = [d.session for d in PATH_ROLLING]
    compared = 0
    for row in rows:
        before = signals.get(sessions[sessions.index(row["session"]) - 1])  # type: ignore[arg-type]  # a Session of the path
        if (
            before is not None
            and before["fit_session"] == signals[row["session"]]["fit_session"]
            and before["z_score"] is not None
        ):
            assert row["previous_z_score"] == pytest.approx(before["z_score"], rel=REL)
            compared += 1
    assert compared >= 4
