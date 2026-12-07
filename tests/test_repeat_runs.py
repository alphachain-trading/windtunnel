"""Repeat runs through Run (ADR 0006, Repeat runs; ADR 0008 checklist; #64).

A repeat run is the same run config run again with the same code and environment, so it
has the same run ID. Under `verify` (the default) there is no up-front check: the second
run runs in full, its rename onto the existing run directory fails and Persistence
compares fingerprints. That is also the path of the loser of a race on one run ID, so the
positive control covers it; its run log's session summaries show that the run ran.

The mismatch is provoked by `NondeterministicStrategy` (decision 9 on #64); the positive
control repeats with the deterministic Scripted strategy.
"""

from __future__ import annotations

import hashlib
import json
import platform
import socket
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from tests.test_walking_skeleton import LONG_AND_SHORT, SESSIONS, make_config
from windtunnel.kernel import RunConfig, RunOutcome, StrategyEntry
from windtunnel.persistence import read_run_result
from windtunnel.run import OnExistingRun, RunError, run


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def snapshot_id(data_root: Path) -> str:
    bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
    return build_snapshot(data_root / "snapshots", SESSIONS, bars)


def nondeterministic_config(snapshot_id: str) -> RunConfig:
    config = make_config(snapshot_id, LONG_AND_SHORT)
    entry = StrategyEntry(
        id="flip",
        component="tests.components.nondeterministic_strategy:NondeterministicStrategy",
        refit_schedule=config.strategies[0].refit_schedule,
        params={},
    )
    return replace(config, strategies=(entry,))


def files_of(directory: Path) -> dict[str, str]:
    """Every file below `directory` by relative path, with the SHA-256 of its bytes."""
    return {
        str(p.relative_to(directory)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


def log_of(data_root: Path, run_id: str, started_at: str) -> str:
    return (data_root / "logs" / f"{run_id}-{started_at}.log").read_text(encoding="utf-8")


def started_ats(data_root: Path, run_id: str) -> list[str]:
    """The started-at part of the run ID's log file names, in time order."""
    return sorted(
        p.name.removeprefix(f"{run_id}-").removesuffix(".log")
        for p in (data_root / "logs").glob(f"{run_id}-*.log")
    )


def manifest(run_dir: Path) -> dict[str, Any]:
    value: dict[str, Any] = json.loads((run_dir / "manifest.json").read_bytes())
    return value


def test_a_repeat_run_is_reproduced_and_the_existing_result_stays(
    data_root: Path, snapshot_id: str
) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT)
    first = run(config, data_root=data_root)
    before = files_of(first.run_dir)

    second = run(config, data_root=data_root)

    assert (first.outcome, second.outcome) == (RunOutcome.NEW, RunOutcome.REPRODUCED)
    assert second.run_id == first.run_id
    assert second.run_dir == first.run_dir
    assert second.performance_metrics == first.performance_metrics
    assert files_of(first.run_dir) == before
    assert sorted(p.name for p in (data_root / "runs").iterdir()) == [first.run_id]

    _, repeat_started_at = started_ats(data_root, first.run_id)
    log = log_of(data_root, first.run_id, repeat_started_at)
    assert "session 2026-03-05" in log
    # Positive control of the "orders placed" checks: the session line carries the summary.
    assert any(
        "session 2026-03-05: " in line and "orders placed" in line for line in log.splitlines()
    )
    fingerprint = manifest(first.run_dir)["fingerprint"]
    assert (
        f"run outcome reproduced: fingerprint {fingerprint}, run directory {first.run_dir}" in log
    )


def test_a_repeat_run_with_a_different_result_goes_to_the_mismatch_directory(
    data_root: Path, snapshot_id: str
) -> None:
    config = nondeterministic_config(snapshot_id)
    first = run(config, data_root=data_root)
    before = files_of(first.run_dir)

    with pytest.raises(RunError) as caught:
        run(config, data_root=data_root)

    _, repeat_started_at = started_ats(data_root, first.run_id)
    mismatch_dir = data_root / "runs" / ".mismatch" / f"{first.run_id}-{repeat_started_at}"
    repeat_log = data_root / "logs" / f"{first.run_id}-{repeat_started_at}.log"
    message = str(caught.value)
    assert message == (
        f"the results under run ID {first.run_id} are non-deterministic; neither result can "
        f"be trusted. Differing tables: allocations, audit_legs, fills, ledger_cash, "
        f"ledger_positions, orders; stored "
        f"run result: {first.run_dir}; new result: {mismatch_dir}; run log: {repeat_log}"
    )
    assert message in repeat_log.read_text(encoding="utf-8")

    # The existing run result is untouched and still readable.
    assert files_of(first.run_dir) == before
    assert read_run_result(first.run_dir).run_id == first.run_id
    assert sorted(p.name for p in (data_root / "runs").iterdir()) == [".mismatch", first.run_id]

    # The new result is complete, with its own run metadata; artifacts are written only
    # for a stored run result, never for a mismatch (ADR 0006, Artifacts).
    assert sorted(files_of(mismatch_dir)) == sorted(
        name for name in before if not name.startswith("artifacts/")
    )
    stored, new = manifest(first.run_dir), manifest(mismatch_dir)
    assert stored["fingerprint"] != new["fingerprint"]
    differing = sorted(
        name
        for name, digest in new["table_digests"].items()
        if stored["table_digests"][name] != digest
    )
    # The flipped weight shows in the leg and its allocation; the record row is equal.
    assert differing == [
        "allocations",
        "audit_legs",
        "fills",
        "ledger_cash",
        "ledger_positions",
        "orders",
    ]
    run_metadata = json.loads((mismatch_dir / "run_metadata.json").read_bytes())
    assert run_metadata["started_at"] == repeat_started_at


def test_skip_returns_the_stored_run_result_without_running(
    data_root: Path, snapshot_id: str
) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT)
    first = run(config, data_root=data_root)
    before = files_of(first.run_dir)

    second = run(config, data_root=data_root, on_existing_run=OnExistingRun.SKIP)

    assert second.outcome is RunOutcome.SKIPPED
    assert second.run_dir == first.run_dir
    assert second.performance_metrics == first.performance_metrics
    assert files_of(first.run_dir) == before
    _, skip_started_at = started_ats(data_root, first.run_id)
    log = log_of(data_root, first.run_id, skip_started_at)
    assert "orders placed" not in log
    fingerprint = manifest(first.run_dir)["fingerprint"]
    assert f"run outcome skipped: fingerprint {fingerprint}, run directory {first.run_dir}" in log


def test_skip_and_fail_without_a_stored_run_result_run_normally(
    data_root: Path, snapshot_id: str
) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT)
    skipped = run(config, data_root=data_root, on_existing_run=OnExistingRun.SKIP)
    assert skipped.outcome is RunOutcome.NEW
    other = make_config(snapshot_id, ())
    failed = run(other, data_root=data_root, on_existing_run=OnExistingRun.FAIL)
    assert failed.outcome is RunOutcome.NEW


def test_fail_keeps_the_existing_run_result(data_root: Path, snapshot_id: str) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT)
    first = run(config, data_root=data_root)
    before = files_of(first.run_dir)
    with pytest.raises(RunError, match="already exists"):
        run(config, data_root=data_root, on_existing_run=OnExistingRun.FAIL)
    assert files_of(first.run_dir) == before


def test_run_metadata_leads_to_the_run_log(data_root: Path, snapshot_id: str) -> None:
    completed = run(make_config(snapshot_id, LONG_AND_SHORT), data_root=data_root)

    run_metadata = json.loads((completed.run_dir / "run_metadata.json").read_bytes())
    assert sorted(run_metadata) == [
        "duration_seconds",
        "hostname",
        "os_kernel_release",
        "started_at",
    ]
    assert started_ats(data_root, completed.run_id) == [run_metadata["started_at"]]
    assert run_metadata["hostname"] == socket.gethostname()
    assert run_metadata["os_kernel_release"] == platform.release()
    assert 0 <= run_metadata["duration_seconds"] < 60
