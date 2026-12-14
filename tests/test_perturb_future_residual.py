"""Perturb the future of a refit of `ResidualPairsTrading`, through Run (#197).

A baseline run on a designed path, then the same run config on the snapshot with every
value after the cut point, the refit session 03-13, perturbed: the bars of the legs and
the factors, the later dividends, and one factor dividend added. The refit's fitted state
must be the same in both runs: each `open` until the next refit (03-20) carries it. This
complements the causality contract test (ADR 0007), which stays in force.

Baseline and perturbed run open on different sessions and in different directions, since
a decision's z-score reads the perturbed closes, so the runs are compared by what each
open carries, not by session (D3, D6 on #197). What enters only the z-score is out of
this module's reach (D7 on #197).

The path is case b of `test_residual_pairs_trading` (factors MKT and SEC) with the steps
of its test 3, where the expected fit of 03-13 is derived. The time stop closes an intent
within the week, so the run also opens after the next refit. A RuntimeWarning is an error
in this module.

Every test runs under each `z_score` kind (R1 on #197; D7 on #215). Under "rolling" and
"ewm" mean and standard deviation are those of each open's decision (D16 on #212), so an
open carries the refit's constants, loadings, session and β; their run config has its own
window and thresholds (lookback 7, min_observations 6, ewm half_life 8, `entry_z` 1.5,
`exit_z` 0.5). An independent scratch model (in the PR of #215) gives, under "rolling",
baseline opens on 03-16 (z -1.848) and 03-23, perturbed on 03-16 (z +1.865) and 03-18;
under "ewm", baseline on 03-16 (z -1.630) and 03-24, perturbed on 03-16 (z +1.653) and
03-18.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Final

import pytest

from tests.perturb_future import run_on_perturbed_future
from tests.test_pairs_trading import REL, open_record, open_weights, time_stop
from tests.test_perturb_future import Runs, bars_by_key, opens_between
from tests.test_residual_pairs_trading import (
    AAA,
    BBB,
    CASE_B,
    CASES,
    INSTRUMENTS,
    MKT,
    SEC,
    STEPS_3,
    WINDOW_DIVIDENDS,
    Design,
    assert_fit,
    assert_model,
    config,
    day,
    params,
    reference,
    snapshot,
    tables_of,
)
from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import Dividend, read_snapshot

pytestmark = pytest.mark.filterwarnings("error::RuntimeWarning")

CUT: Final = day(13)
NEXT_REFIT: Final = day(20)
# After the cut point, on a leg and on a factor (D2 on #197).
LATER_DIVIDENDS: Final = {(AAA, day(17)): 0.3, (MKT, day(18)): 2.0}
# Only in the perturbed copy (D1 on #197).
ADDED_DIVIDEND: Final = Dividend(SEC, day(19), 0.2)
# The z_score group and thresholds per kind (D7 on #215).
WINDOWED: Final[dict[str, Any]] = {
    "entry_conditions": ({"kind": "z_threshold", "entry_z": "1.5"},),
    "exit_z": "0.5",
}
Z_SCORE_BY_KIND: Final[dict[str, dict[str, Any]]] = {
    "frozen": {"z_score": {"kind": "frozen"}},
    "rolling": {
        "z_score": {"kind": "rolling", "lookback": 7, "min_observations": 6},
        **WINDOWED,
    },
    "ewm": {
        "z_score": {"kind": "ewm", "lookback": 7, "min_observations": 6, "half_life": 8},
        **WINDOWED,
    },
}


@pytest.fixture(scope="module", params=list(Z_SCORE_BY_KIND))
def runs(tmp_path_factory: pytest.TempPathFactory, request: pytest.FixtureRequest) -> Runs:
    kind: str = request.param
    data_root = tmp_path_factory.mktemp("perturb_future_residual") / "data"
    design = Design(CASE_B, STEPS_3, later_dividends=LATER_DIVIDENDS)
    snapshot_id = snapshot(data_root, design)
    strategy_params = params(
        two_factors=True, exits=[time_stop(2, "none")], **Z_SCORE_BY_KIND[kind]
    )
    run_config = config(snapshot_id, day(25), strategy_params)
    return Runs(
        data_root / "snapshots",
        snapshot_id,
        tables_of(data_root, run_config),
        run_on_perturbed_future(
            run_config, CUT, added_dividends=(ADDED_DIVIDEND,), data_root=data_root
        ),
        kind,
    )


def dividends_by_key(store: Path, snapshot_id: str) -> dict[tuple[str, Session], float]:
    rows = read_snapshot(store, snapshot_id).dividends.to_pylist()
    return {(row["instrument"], row["ex_session"]): row["cash_per_share"] for row in rows}


def key(instrument: Instrument, session: Session) -> tuple[str, Session]:
    return str(instrument), session


def test_the_perturbed_snapshot_differs_exactly_after_the_cut(runs: Runs) -> None:
    # Without it, the comparison below holds trivially for a helper that perturbs
    # nothing, or ignores the added dividend (D4 on #197).
    original = bars_by_key(runs.store, runs.snapshot_id)
    perturbed = bars_by_key(runs.store, runs.perturbed.snapshot_id)
    assert perturbed.keys() == original.keys()
    assert {instrument for instrument, _ in original} == {str(i) for i in INSTRUMENTS}
    for (instrument, session), row in original.items():
        for field in ("open", "high", "low", "close", "volume"):
            unchanged = perturbed[instrument, session][field] == row[field]
            assert unchanged == (session <= CUT), f"{instrument} {session} {field}"
    window = {key(*k): cash for k, cash in WINDOW_DIVIDENDS.items()}
    later = {key(*k): cash for k, cash in LATER_DIVIDENDS.items()}
    assert dividends_by_key(runs.store, runs.snapshot_id) == window | later
    after = dividends_by_key(runs.store, runs.perturbed.snapshot_id)
    assert {k: v for k, v in after.items() if k[1] <= CUT} == window
    # By its own factor 1.5, not by a bar's (D2 on #164).
    assert {k: v for k, v in after.items() if k[1] > CUT} == {
        key(AAA, day(17)): pytest.approx(0.45),
        key(MKT, day(18)): pytest.approx(3.0),
        key(ADDED_DIVIDEND.instrument, ADDED_DIVIDEND.ex_session): 0.2,
    }


@pytest.mark.parametrize("runs", ["frozen"], indirect=True)
def test_every_open_up_to_the_next_refit_carries_the_state_of_the_refit_at_the_cut(
    runs: Runs,
) -> None:
    beta, mean, sd = CASES["b"][2]
    references: set[str | None] = set()
    ratios: set[float] = set()
    for tables in (runs.baseline, runs.perturbed.tables):
        intents = opens_between(tables, CUT, NEXT_REFIT)
        assert intents
        for intent_id in intents:
            parsed = reference(tables, intent_id)
            assert_model(parsed, CASE_B)
            assert_fit(parsed, CUT, beta, mean, sd)
            weights = open_weights(tables, intent_id)
            direction, second = weights[BBB], weights[AAA]
            assert direction in (1.0, -1.0)  # +1 long spread, -1 short
            assert second == pytest.approx(-direction * beta, rel=REL)
            assert second is not None
            ratios.add(second / direction)
            references.add(open_record(tables, intent_id).strategy_reference)
    # Exactly the same in both runs, not only within the tolerance above (D6 on #197).
    assert len(references) == 1
    assert len(ratios) == 1


@pytest.mark.parametrize("runs", ["rolling", "ewm"], indirect=True)
def test_every_open_up_to_the_next_refit_carries_the_model_of_the_refit_at_the_cut(
    runs: Runs,
) -> None:
    # R1 on #197: constants, loadings, refit session and β of the refit at the cut and one
    # leg-weight ratio; mean and standard deviation are the decision's (D16 on #212).
    beta, mean, sd = CASES["b"][2]
    ratios: set[float] = set()
    statistics: list[tuple[float, float]] = []
    for tables in (runs.baseline, runs.perturbed.tables):
        intents = opens_between(tables, CUT, NEXT_REFIT)
        assert intents
        for intent_id in intents:
            parsed = reference(tables, intent_id)
            assert_model(parsed, CASE_B)
            assert parsed["refit_session"] == CUT.isoformat()
            assert parsed["hedge_ratio"] == pytest.approx(beta, rel=REL)
            weights = open_weights(tables, intent_id)
            direction, second = weights[BBB], weights[AAA]
            assert direction in (1.0, -1.0)  # +1 long spread, -1 short
            assert second == pytest.approx(-direction * beta, rel=REL)
            assert second is not None
            ratios.add(second / direction)
            statistics.append((parsed["mean"], parsed["standard_deviation"]))
    assert len(ratios) == 1
    # Control: the kind is live; some open records statistics other than the refit's.
    assert any(
        not (math.isclose(m, mean, rel_tol=REL) and math.isclose(s, sd, rel_tol=REL))
        for m, s in statistics
    )


def test_the_next_refit_gives_another_strategy_reference(runs: Runs) -> None:
    # Positive control of the comparison above: it does not pass because the fit never
    # changes. No hand value for 03-20, whose window is not designed (D5 on #197).
    earlier = opens_between(runs.baseline, CUT, NEXT_REFIT)
    later = opens_between(runs.baseline, NEXT_REFIT, None)
    assert earlier
    assert later
    references = [
        {open_record(runs.baseline, intent_id).strategy_reference for intent_id in intents}
        for intents in (earlier, later)
    ]
    assert references[0].isdisjoint(references[1])
    refits = [
        {reference(runs.baseline, intent_id)["refit_session"] for intent_id in intents}
        for intents in (earlier, later)
    ]
    assert refits == [{CUT.isoformat()}, {NEXT_REFIT.isoformat()}]
