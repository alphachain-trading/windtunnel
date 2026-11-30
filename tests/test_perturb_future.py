"""Perturb the future of a refit of `PairsTrading`, through Run (#164).

A baseline run on a hand-shaped path, then the same run config on the snapshot with every
value after the cut point, the refit session 03-06, perturbed. The refit's fitted state
must be the same in both runs: each `open` until the next refit (03-13) carries it. This
complements the causality contract test (ADR 0007), which stays in force.

The pair is (BBB, AAA); open = close = exp of the log value; AAA, the second leg, pays a
dividend after the cut point.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest

from tests.perturb_future import PerturbedRun, run_on_perturbed_future
from tests.test_pairs_trading import AAA, Day, config, day, params, snapshot, tables_of
from windtunnel.kernel import ResultTables, Session
from windtunnel.snapshot import Dividend, read_snapshot

CUT: Final = day(6)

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
