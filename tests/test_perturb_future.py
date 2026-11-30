"""Perturb the future of a refit of `PairsTrading`, through Run (#164).

A baseline run on a hand-shaped path, then the same run config on the snapshot with every
value after the cut point, the refit session 03-06, perturbed. The refit's fitted state
must be the same in both runs: each `open` until the next refit (03-13) carries it. This
complements the causality contract test (ADR 0007), which stays in force.

The refit of 03-06 fits β 0.5, mean 1 and standard deviation sqrt(0.0002) over 03-03..03-06,
that of 03-13 fits β 0.6618, mean 0.4786 and standard deviation 0.01266 over 03-10..03-13.
Baseline: a long open on 03-10 and, after 03-13, on 03-16. Perturbed: short opens on 03-09
and 03-11. The opens fall on different sessions, since a decision's z-score reads the
perturbed closes, so the runs are compared by what each open carries, not by session.

The pair is (BBB, AAA); open = close = exp of the log value; AAA, the second leg, pays a
dividend after the cut point.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest

from tests.perturb_future import PerturbedRun, run_on_perturbed_future
from tests.test_pairs_trading import (
    AAA,
    BBB,
    REL,
    Day,
    assert_fit,
    config,
    day,
    open_record,
    open_weights,
    params,
    reference,
    snapshot,
    tables_of,
)
from windtunnel.kernel import Lifecycle, ResultTables, Session
from windtunnel.snapshot import Dividend, read_snapshot

CUT: Final = day(6)
NEXT_REFIT: Final = day(13)

PATH: Final = (
    Day(day(2), "2.625", "3.25"),
    Day(day(3), "2.51", "3.0"),
    Day(day(4), "2.61", "3.2"),
    Day(day(5), "2.53", "3.1"),
    Day(day(6), "2.65", "3.3"),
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


@dataclass(frozen=True, slots=True)
class Runs:
    """The baseline run and the run on the perturbed snapshot."""

    store: Path
    snapshot_id: str
    baseline: ResultTables
    perturbed: PerturbedRun


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> Runs:
    data_root = tmp_path_factory.mktemp("perturb_future") / "data"
    snapshot_id = snapshot(data_root, PATH, dividends=(DIVIDEND,))
    run_config = config(snapshot_id, day(2), day(5), day(18), params(exits=()))
    return Runs(
        data_root / "snapshots",
        snapshot_id,
        tables_of(data_root, run_config),
        run_on_perturbed_future(run_config, CUT, data_root=data_root),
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
    assert after["cash_per_share"] != before["cash_per_share"]


def opens_between(tables: ResultTables, first: Session, end: Session | None) -> list[str]:
    """The intent IDs opened by a decision in [first, end), `end` None meaning no end."""
    return [
        r.intent_id
        for r in tables.audit_records
        if r.lifecycle == Lifecycle.OPEN and first <= r.session and (end is None or r.session < end)
    ]


def assert_carries(
    tables: ResultTables, intent_id: str, refit: Session, beta: float, mean: float, sd: float
) -> None:
    """The open weights the second leg -β (long) or +β (short) and references the fit."""
    weights = open_weights(tables, intent_id)
    first = weights[BBB]
    assert first in (1.0, -1.0)
    assert weights[AAA] == pytest.approx(-first * beta, rel=REL)
    assert_fit(reference(tables, intent_id), refit, beta, mean, sd)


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
    for intent_id in later:
        assert_carries(
            runs.baseline,
            intent_id,
            NEXT_REFIT,
            0.6618181818181826,
            0.47860928031582206,
            0.012658689673201665,
        )
