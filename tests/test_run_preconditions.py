"""Run's preconditions on the snapshot, each through `run(...)` (#54; ADR 0002, 0004, 0005).

A failed precondition fails the run after the run ID: the failure is in the run log and
no run result exists. Integrity failures are `SnapshotError`s of the reader, the other
failures `RunError`s. `test_a_run_that_meets_every_precondition_leaves_a_run_result` is
the positive control of the "no run result" assertions.
"""

from __future__ import annotations

import hashlib
import json
import re
import stat
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from tests.test_walking_skeleton import (
    AAA,
    BBB,
    LONG_AND_SHORT,
    S2,
    SESSIONS,
    make_config,
    visible_entries,
)
from windtunnel.kernel import Instrument, RunConfig, Session, StrategyEntry
from windtunnel.run import RunError, run
from windtunnel.snapshot import SnapshotError
from windtunnel.snapshot.manifest import canonical_bytes
from windtunnel.snapshot.schema import SNAPSHOT_SCHEMA_VERSION

SUNDAY = Session(date(2026, 3, 1))  # before S0
SATURDAY = Session(date(2026, 3, 7))  # after S4
MONDAY_AFTER = Session(date(2026, 3, 9))


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def snapshot_id(data_root: Path) -> str:
    bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
    return build_snapshot(data_root / "snapshots", SESSIONS, bars)


def snapshot_dir(data_root: Path, snapshot_id: str) -> Path:
    return data_root / "snapshots" / snapshot_id


def make_writable(path: Path) -> None:
    path.chmod(path.stat().st_mode | stat.S_IWUSR)


def assert_fails_without_run_result(
    config: RunConfig, data_root: Path, error: type[Exception], message: str
) -> None:
    """The run raises `error` matching `message`, logs it, and leaves no run result."""
    with pytest.raises(error, match=message):
        run(config, data_root=data_root)
    assert visible_entries(data_root / "runs") == []
    (log,) = (data_root / "logs").iterdir()
    assert re.search(
        rf"^\w{{64}} .* ERROR windtunnel\.run\.runner: run failed: .*{message}",
        log.read_text(encoding="utf-8"),
        re.MULTILINE,
    )


def test_a_run_that_meets_every_precondition_leaves_a_run_result(
    data_root: Path, snapshot_id: str
) -> None:
    run(make_config(snapshot_id, LONG_AND_SHORT), data_root=data_root)
    assert len(visible_entries(data_root / "runs")) == 1


def test_a_tampered_data_file_is_detected(data_root: Path, snapshot_id: str) -> None:
    # One appended byte in `bars.parquet`; the manifest still lists the original hash.
    bars = snapshot_dir(data_root, snapshot_id) / "bars.parquet"
    make_writable(bars)
    bars.write_bytes(bars.read_bytes() + b"\0")
    assert_fails_without_run_result(
        make_config(snapshot_id, LONG_AND_SHORT),
        data_root,
        SnapshotError,
        r"bars\.parquet does not match its hash in the manifest",
    )


def test_a_tampered_manifest_is_detected(data_root: Path, snapshot_id: str) -> None:
    # The manifest bytes change under an unchanged snapshot ID.
    manifest = snapshot_dir(data_root, snapshot_id) / "manifest.json"
    make_writable(manifest)
    manifest.write_bytes(manifest.read_bytes() + b" ")
    assert_fails_without_run_result(
        make_config(snapshot_id, LONG_AND_SHORT),
        data_root,
        SnapshotError,
        r"manifest\.json does not hash to the snapshot ID",
    )


def test_a_data_file_listed_in_the_manifest_but_missing_fails_with_a_snapshot_error(
    data_root: Path, snapshot_id: str
) -> None:
    directory = snapshot_dir(data_root, snapshot_id)
    make_writable(directory)
    (directory / "dividends.parquet").unlink()
    assert_fails_without_run_result(
        make_config(snapshot_id, LONG_AND_SHORT),
        data_root,
        SnapshotError,
        r"dividends\.parquet is listed but missing",
    )


def test_a_snapshot_without_a_manifest_fails_with_a_snapshot_error(
    data_root: Path, snapshot_id: str
) -> None:
    directory = snapshot_dir(data_root, snapshot_id)
    make_writable(directory)
    (directory / "manifest.json").unlink()
    assert_fails_without_run_result(
        make_config(snapshot_id, LONG_AND_SHORT),
        data_root,
        SnapshotError,
        r"manifest\.json is missing",
    )


def reid_with_changed_manifest(
    data_root: Path, snapshot_id: str, change: Callable[[dict[str, Any]], None]
) -> str:
    """Copy a snapshot under the ID of its changed manifest, so the ID check passes."""
    source = snapshot_dir(data_root, snapshot_id)
    raw: dict[str, Any] = json.loads((source / "manifest.json").read_bytes())
    change(raw)
    data = canonical_bytes(raw)
    new_id = hashlib.sha256(data).hexdigest()
    target = source.parent / new_id
    target.mkdir()
    for path in source.iterdir():
        (target / path.name).write_bytes(path.read_bytes())
    (target / "manifest.json").write_bytes(data)
    return new_id


def set_version(version: object) -> Callable[[dict[str, Any]], None]:
    def change(raw: dict[str, Any]) -> None:
        raw["snapshot_schema_version"] = version

    return change


def test_an_unknown_snapshot_schema_version_is_rejected(data_root: Path, snapshot_id: str) -> None:
    unknown = SNAPSHOT_SCHEMA_VERSION + 1
    new_id = reid_with_changed_manifest(data_root, snapshot_id, set_version(unknown))
    assert_fails_without_run_result(
        make_config(new_id, LONG_AND_SHORT),
        data_root,
        SnapshotError,
        rf"unknown snapshot_schema_version {unknown}",
    )


def test_a_boolean_snapshot_schema_version_is_rejected(data_root: Path, snapshot_id: str) -> None:
    # JSON `true` equals the integer 1 in Python, the current version.
    assert SNAPSHOT_SCHEMA_VERSION == 1
    new_id = reid_with_changed_manifest(data_root, snapshot_id, set_version(True))
    assert_fails_without_run_result(
        make_config(new_id, LONG_AND_SHORT),
        data_root,
        SnapshotError,
        r"unknown snapshot_schema_version True",
    )


def test_the_schema_version_is_checked_before_the_file_hashes(
    data_root: Path, snapshot_id: str
) -> None:
    # The manifest of version + 1 is not read further, so its tampered file goes unseen.
    new_id = reid_with_changed_manifest(
        data_root, snapshot_id, set_version(SNAPSHOT_SCHEMA_VERSION + 1)
    )
    bars = snapshot_dir(data_root, new_id) / "bars.parquet"
    bars.write_bytes(bars.read_bytes() + b"\0")
    assert_fails_without_run_result(
        make_config(new_id, LONG_AND_SHORT),
        data_root,
        SnapshotError,
        r"unknown snapshot_schema_version",
    )


def test_a_data_file_the_manifest_lists_no_hash_for_fails(
    data_root: Path, snapshot_id: str
) -> None:
    def drop_hash(raw: dict[str, Any]) -> None:
        del raw["file_hashes"]["splits.parquet"]

    new_id = reid_with_changed_manifest(data_root, snapshot_id, drop_hash)
    assert_fails_without_run_result(
        make_config(new_id, LONG_AND_SHORT),
        data_root,
        SnapshotError,
        r"the manifest lists no hash for splits\.parquet",
    )


@pytest.mark.parametrize(
    ("field", "dates"),
    [
        # Each case keeps the ordering of RunConfig and puts a non-session in one field
        # (the checks run in the order history_start, period_start, period_end).
        pytest.param("history_start", {"history_start": SUNDAY}, id="history_start"),
        pytest.param(
            "period_start",
            {"period_start": SATURDAY, "period_end": MONDAY_AFTER},
            id="period_start",
        ),
        pytest.param("period_end", {"period_end": SATURDAY}, id="period_end"),
    ],
)
def test_a_period_date_that_is_not_a_session_of_the_calendar_fails(
    data_root: Path, snapshot_id: str, field: str, dates: dict[str, Session]
) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT, **dates)
    assert_fails_without_run_result(
        config,
        data_root,
        RunError,
        rf"{field} {dates[field]} is not a session of the snapshot's calendar",
    )


def test_an_instrument_not_in_the_snapshot_fails(data_root: Path, snapshot_id: str) -> None:
    config = replace(
        make_config(snapshot_id, LONG_AND_SHORT), instruments=(AAA, BBB, Instrument("CCC"))
    )
    assert_fails_without_run_result(
        config, data_root, RunError, r"instruments not in the snapshot: CCC"
    )


def test_a_price_basis_that_differs_from_the_strategys_fails(
    data_root: Path, snapshot_id: str
) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT)
    (entry,) = config.strategies
    raw_entry = StrategyEntry(
        id=entry.id,
        component="tests.components.raw_scripted_strategy:RawScriptedStrategy",
        refit_schedule=entry.refit_schedule,
        params=entry.params,
    )
    assert_fails_without_run_result(
        replace(config, strategies=(raw_entry,)),
        data_root,
        RunError,
        r"the snapshot's price basis is 'split_adjusted', the strategy requires 'raw'",
    )


def min_history_config(snapshot_id: str, min_history: int) -> RunConfig:
    config = make_config(snapshot_id, (), period_start=S2)
    (entry,) = config.strategies
    params = {**entry.params, "min_history": min_history}
    return replace(config, strategies=(replace(entry, params=params),))


@pytest.fixture
def snapshot_id_with_a_gap(data_root: Path) -> str:
    # AAA has no bar on S0, a session of the history window [S0, S2).
    bars = constant("AAA", SESSIONS[1:], 10.0) + constant("BBB", SESSIONS, 20.0)
    return build_snapshot(data_root / "snapshots", SESSIONS, bars)


def test_a_history_window_with_fewer_sessions_than_min_history_fails(
    data_root: Path, snapshot_id_with_a_gap: str
) -> None:
    # [S0, S2) holds two sessions.
    assert_fails_without_run_result(
        min_history_config(snapshot_id_with_a_gap, 3),
        data_root,
        RunError,
        r"holds 2 sessions, the strategy needs min_history 3",
    )


def test_min_history_counts_calendar_sessions_not_bars(
    data_root: Path, snapshot_id_with_a_gap: str
) -> None:
    # Exactly min_history sessions in [S0, S2), though AAA has a bar on only one of them.
    run(min_history_config(snapshot_id_with_a_gap, 2), data_root=data_root)
    assert len(visible_entries(data_root / "runs")) == 1
