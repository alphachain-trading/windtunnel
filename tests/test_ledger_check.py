"""Run checks that `ledger_cash` has one row per period session (#92; ADR 0006, Ledger).

A ledger without exactly one row per session from `period_start` to `period_end` of the
snapshot's calendar fails the run before the run result is written, so no run directory
exists. `test_the_native_backend_leaves_one_ledger_row_per_period_session` is the positive
control of the "no run directory" assertions.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest

from tests.components.misrouting_backend import (
    DroppedFinalLedgerCloseBackend,
    ExtraLedgerSessionBackend,
)
from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from tests.test_walking_skeleton import (
    LONG_AND_SHORT,
    S1,
    S2,
    S3,
    SESSIONS,
    make_config,
    visible_entries,
)
from windtunnel.persistence import read_run_result
from windtunnel.run import RunError, run
from windtunnel.run.backend_registry import BACKENDS


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def snapshot_id(data_root: Path) -> str:
    bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
    return build_snapshot(data_root / "snapshots", SESSIONS, bars)


def test_a_backend_that_skips_the_final_ledger_close_fails_the_run(
    data_root: Path, snapshot_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(BACKENDS, "dropped_final_close", DroppedFinalLedgerCloseBackend)
    config = make_config(snapshot_id, LONG_AND_SHORT, backend="dropped_final_close")
    message = (
        "ledger_cash does not hold one row per session from 2026-03-03 to 2026-03-06: "
        "missing ['2026-03-06'], unexpected []"
    )
    with pytest.raises(RunError, match=re.escape(message)):
        run(config, data_root=data_root)
    assert visible_entries(data_root / "runs") == []


def test_the_native_backend_leaves_one_ledger_row_per_period_session(
    data_root: Path, snapshot_id: str
) -> None:
    # period_end is S3 in a snapshot through S4: a range ending at the calendar's last
    # session would fail the run.
    config = replace(make_config(snapshot_id, LONG_AND_SHORT), period_end=S3)
    completed = run(config, data_root=data_root)
    assert [r.session for r in read_run_result(completed.run_dir).tables.ledger_cash] == [
        S1,
        S2,
        S3,
    ]
    assert len(visible_entries(data_root / "runs")) == 1


def test_a_session_without_bars_still_has_a_ledger_row(data_root: Path) -> None:
    bars = [
        b
        for b in constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
        if b.session != S2
    ]
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars)
    completed = run(make_config(snapshot_id, LONG_AND_SHORT), data_root=data_root)
    sessions = [r.session for r in read_run_result(completed.run_dir).tables.ledger_cash]
    assert S2 in sessions
    assert len(sessions) == 4


def test_a_backend_that_closes_a_session_outside_the_period_fails_the_run(
    data_root: Path, snapshot_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(BACKENDS, "extra_session", ExtraLedgerSessionBackend)
    config = make_config(snapshot_id, LONG_AND_SHORT, backend="extra_session")
    message = (
        "ledger_cash does not hold one row per session from 2026-03-03 to 2026-03-06: "
        "missing [], unexpected ['2026-03-02']"
    )
    with pytest.raises(RunError, match=re.escape(message)):
        run(config, data_root=data_root)
    assert visible_entries(data_root / "runs") == []
