"""Perturb the future of a refit of `PairsTrading`, through Run (#164).

A baseline run on a hand-shaped path, then the same run config on the snapshot with every
value after the cut point, the refit session 03-06, perturbed. The refit's fitted state
must be the same in both runs: each `open` until the next refit (03-13) carries it. This
complements the causality contract test (ADR 0007), which stays in force.

Baseline and perturbed run open on different sessions, since a decision's z-score reads the
perturbed closes, so the runs are compared by what each open carries, not by session.

Every test runs under each `z_score` kind (R8 on #164; D7, D9 on #215). Under "frozen" an
open carries the whole fitted state of the refit, mean and standard deviation included.
Under "rolling" and "ewm" mean and standard deviation are those of the open's decision
(D16 on #212), so an open carries the refit's session, β and leg weights; their run config
has its own window and thresholds (lookback 4, min_observations 4, ewm half_life 4,
`entry_z` 1 of its `z_threshold`, `exit_z` 0.2), so that each run opens in [03-06, 03-13).
An independent scratch model (in the PR of #215) gives, under "rolling", baseline opens on
03-10 (z -1.242) and 03-13, perturbed on 03-09 (z +1.423); under "ewm", baseline on 03-10
(z -1.104) and 03-16,
perturbed on 03-09 (z +1.212).

The pair is (BBB, AAA); open = close = exp of the log value; AAA, the second leg, pays a
dividend after the cut point.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import pytest

from tests.perturb_future import PerturbedRun, run_on_perturbed_future
from tests.test_pairs_trading import (
    AAA,
    BBB,
    PATH_A,
    REL,
    Day,
    assert_fit,
    config,
    day,
    ewm,
    open_record,
    open_weights,
    params,
    reference,
    rolling,
    snapshot,
    tables_of,
)
from windtunnel.kernel import Lifecycle, ResultTables, Session
from windtunnel.snapshot import Dividend, read_snapshot

CUT: Final = day(6)
NEXT_REFIT: Final = day(13)

# 03-02..03-06 are those of `PATH_A`, where the fit of 03-06 over 03-03..03-06 is derived:
# β 0.5, mean 1, standard deviation sqrt(0.0002).
# The refit of 03-13 reads 03-10..03-13, all after the dividend, so AAA's log total-return
# index there is x + d with d = ln(1 + 0.2 / exp(3.1)), 3.1 being x on the ex-session:
# y = [2.52, 2.574, 2.60, 2.55] with mean 2.561, x = [3.1, 3.15, 3.2, 3.1] with mean 3.1375,
# Sxx = 0.006875, Sxy = 0.00455, Syy = 0.003492, so β = Sxy / Sxx = 182/275,
# mean = 2.561 - β (3.1375 + d), sd = sqrt((Syy - β Sxy) / 3).
# z of each decision under the fit in force (the entry's while an intent is active):
#   baseline  03-09 0.00, 03-10 -2.44 open long, 03-11 -0.39 close, 03-12 -0.32,
#             03-13 +1.09, 03-16 -3.35 open long, 03-17 -0.19 close
#   perturbed 03-09 +5.04 open short, 03-10 -6.78 close, 03-11 +7.11 open short,
#             03-12 -7.39 close, 03-18 +3.59 open short
PATH: Final = (
    *PATH_A[:5],
    Day(day(9), "2.60", "3.2"),
    Day(day(10), "2.52", "3.1"),
    Day(day(11), "2.574", "3.15"),
    Day(day(12), "2.60", "3.2"),
    Day(day(13), "2.55", "3.1"),
    Day(day(16), "2.56", "3.2"),
    Day(day(17), "2.60", "3.2"),
    Day(day(18), "2.62", "3.25"),
)
DIVIDEND: Final = Dividend(AAA, day(10), 0.2)
# The strategy parameters per `z_score` kind (D7 on #215).
WINDOWED: Final[dict[str, Any]] = {
    "entry_conditions": ({"kind": "z_threshold", "entry_z": "1"},),
    "exit_z": "0.2",
}
PARAMS_BY_KIND: Final[dict[str, dict[str, Any]]] = {
    "frozen": params(exits=()),
    "rolling": params(exits=(), z_score=rolling(lookback=4, min_observations=4), **WINDOWED),
    "ewm": params(exits=(), z_score=ewm(lookback=4, min_observations=4, half_life=4), **WINDOWED),
}


@dataclass(frozen=True, slots=True)
class Runs:
    """The baseline run and the run on the perturbed snapshot."""

    store: Path
    snapshot_id: str
    baseline: ResultTables
    perturbed: PerturbedRun
    kind: str


@pytest.fixture(scope="module", params=list(PARAMS_BY_KIND))
def runs(tmp_path_factory: pytest.TempPathFactory, request: pytest.FixtureRequest) -> Runs:
    kind: str = request.param
    data_root = tmp_path_factory.mktemp("perturb_future") / "data"
    snapshot_id = snapshot(data_root, PATH, dividends=(DIVIDEND,))
    run_config = config(snapshot_id, day(2), day(5), day(18), PARAMS_BY_KIND[kind])
    return Runs(
        data_root / "snapshots",
        snapshot_id,
        tables_of(data_root, run_config),
        run_on_perturbed_future(run_config, CUT, added_dividends=(), data_root=data_root),
        kind,
    )


def bars_by_key(store: Path, snapshot_id: str) -> dict[tuple[str, Session], dict[str, object]]:
    rows = read_snapshot(store, snapshot_id).bars.to_pylist()
    return {(row["instrument"], row["session"]): row for row in rows}


def test_the_perturbed_snapshot_differs_exactly_after_the_cut(runs: Runs) -> None:
    # Without it, the comparison below holds trivially for a helper that perturbs
    # nothing (D1 on #164).
    original = bars_by_key(runs.store, runs.snapshot_id)
    perturbed = bars_by_key(runs.store, runs.perturbed.snapshot_id)
    assert perturbed.keys() == original.keys()
    for (instrument, session), row in original.items():
        for field in ("open", "high", "low", "close", "volume"):
            unchanged = perturbed[instrument, session][field] == row[field]
            assert unchanged == (session <= CUT), f"{instrument} {session} {field}"
    (before,) = read_snapshot(runs.store, runs.snapshot_id).dividends.to_pylist()
    (after,) = read_snapshot(runs.store, runs.perturbed.snapshot_id).dividends.to_pylist()
    assert before["cash_per_share"] == 0.2
    # By its own factor 1.5, not by a bar's (D2 on #164).
    assert after["cash_per_share"] == pytest.approx(0.3)


def opens_between(tables: ResultTables, first: Session, end: Session | None) -> list[str]:
    """The intent IDs opened by a decision in [first, end), `end` None meaning no end."""
    return [
        r.intent_id
        for r in tables.audit_records
        if r.lifecycle == Lifecycle.OPEN and first <= r.session and (end is None or r.session < end)
    ]


def assert_weights(tables: ResultTables, intent_id: str, refit: Session, beta: float) -> None:
    """The open weights the second leg -β (long) or +β (short) and references the refit's
    session and β."""
    weights = open_weights(tables, intent_id)
    direction = weights[BBB]  # +1 long spread, -1 short
    assert direction in (1.0, -1.0)
    assert weights[AAA] == pytest.approx(-direction * beta, rel=REL)
    parsed = reference(tables, intent_id)
    assert parsed["refit_session"] == refit.isoformat()
    assert parsed["hedge_ratio"] == pytest.approx(beta, rel=REL)


def assert_carries(
    tables: ResultTables, intent_id: str, refit: Session, beta: float, mean: float, sd: float
) -> None:
    """The open weights the second leg -β (long) or +β (short) and references the fit."""
    assert_weights(tables, intent_id, refit, beta)
    assert_fit(reference(tables, intent_id), refit, beta, mean, sd)


@pytest.mark.parametrize("runs", ["frozen"], indirect=True)
def test_every_open_up_to_the_next_refit_carries_the_state_of_the_refit_at_the_cut(
    runs: Runs,
) -> None:
    references: set[str | None] = set()
    for tables in (runs.baseline, runs.perturbed.tables):
        intents = opens_between(tables, CUT, NEXT_REFIT)
        assert intents
        for intent_id in intents:
            assert_carries(tables, intent_id, CUT, 0.5, 1.0, math.sqrt(0.0002))
            references.add(open_record(tables, intent_id).strategy_reference)
    # Exactly the same in both runs, not only within the tolerance above.
    assert len(references) == 1


@pytest.mark.parametrize("runs", ["rolling", "ewm"], indirect=True)
def test_every_open_up_to_the_next_refit_carries_the_refit_at_the_cut_and_its_own_statistics(
    runs: Runs,
) -> None:
    # R8 on #164: refit session, β and leg weights of the refit at the cut; mean and
    # standard deviation are the decision's (D16 on #212).
    statistics: list[tuple[float, float]] = []
    ratios: set[float] = set()
    for tables in (runs.baseline, runs.perturbed.tables):
        intents = opens_between(tables, CUT, NEXT_REFIT)
        assert intents
        for intent_id in intents:
            assert_weights(tables, intent_id, CUT, 0.5)
            weights = open_weights(tables, intent_id)
            direction, second = weights[BBB], weights[AAA]
            assert direction is not None and second is not None
            ratios.add(second / direction)
            parsed = reference(tables, intent_id)
            statistics.append((parsed["mean"], parsed["standard_deviation"]))
    # One leg-weight ratio in both runs, exactly (R8 on #164).
    assert len(ratios) == 1
    # Control: the kind is live; some open records statistics other than the refit's.
    assert any(
        not (
            math.isclose(mean, 1.0, rel_tol=REL)
            and math.isclose(sd, math.sqrt(0.0002), rel_tol=REL)
        )
        for mean, sd in statistics
    )


def test_the_next_refit_changes_the_hedge_ratio(runs: Runs) -> None:
    # Positive control of the comparison above: across two refits of the baseline run the
    # hedge ratios differ, so it does not pass because β never changes.
    earlier = opens_between(runs.baseline, CUT, NEXT_REFIT)
    later = opens_between(runs.baseline, NEXT_REFIT, None)
    assert earlier
    assert later
    betas = [
        {reference(runs.baseline, intent_id)["hedge_ratio"] for intent_id in intents}
        for intents in (earlier, later)
    ]
    assert betas[0].isdisjoint(betas[1])
    beta = 182 / 275
    mean = 2.561 - beta * (3.1375 + math.log1p(0.2 / math.exp(3.1)))
    sd = math.sqrt((0.003492 - beta * 0.00455) / 3)
    for intent_id in later:
        if runs.kind == "frozen":
            assert_carries(runs.baseline, intent_id, NEXT_REFIT, beta, mean, sd)
        else:
            # D9 on #215: mean and standard deviation are the decision's.
            assert_weights(runs.baseline, intent_id, NEXT_REFIT, beta)
