"""The data root's precedence, default and start log line, through Run and
`resolve_data_root` (#86; ADR 0002, Data root).

`tests/conftest.py` removes `WINDTUNNEL_DATA` and points the platform default at
`default_data_root`, so nothing here touches the real data root.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from tests.test_walking_skeleton import LONG_AND_SHORT, SESSIONS, make_config
from windtunnel.run import (
    CompletedRun,
    DataRootSource,
    ResolvedDataRoot,
    RunError,
    resolve_data_root,
    run,
)
from windtunnel.snapshot import SnapshotNotFoundError

VARIABLE = "WINDTUNNEL_DATA"


def with_snapshot(root: Path) -> str:
    """Build the test snapshot into `root`'s snapshot store and return its ID."""
    bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
    return build_snapshot(root / "snapshots", SESSIONS, bars)


@pytest.fixture
def argument_root(tmp_path: Path) -> Path:
    return tmp_path / "argument"


@pytest.fixture
def variable_root(tmp_path: Path) -> Path:
    return tmp_path / "variable"


def run_log_text(completed: CompletedRun, root: Path) -> str:
    [log] = (root / "logs").glob(f"{completed.run_id}-*.log")
    return log.read_text(encoding="utf-8")


def test_the_argument_wins_over_the_variable(
    argument_root: Path, variable_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_id = with_snapshot(argument_root)
    with_snapshot(variable_root)
    monkeypatch.setenv(VARIABLE, str(variable_root))

    completed = run(make_config(snapshot_id, LONG_AND_SHORT), data_root=argument_root)

    assert completed.run_dir.parent == argument_root / "runs"
    assert not (variable_root / "runs").exists()
    assert resolve_data_root(argument_root) == ResolvedDataRoot(
        argument_root, DataRootSource.ARGUMENT
    )


def test_the_variable_wins_over_the_default(
    variable_root: Path, default_data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_id = with_snapshot(variable_root)
    monkeypatch.setenv(VARIABLE, str(variable_root))

    completed = run(make_config(snapshot_id, LONG_AND_SHORT))

    assert completed.run_dir.parent == variable_root / "runs"
    assert not default_data_root.exists()
    assert resolve_data_root() == ResolvedDataRoot(variable_root, DataRootSource.VARIABLE)


@pytest.mark.parametrize("variable", [None, ""], ids=["unset", "empty"])
def test_the_default_applies_when_neither_is_given(
    default_data_root: Path, monkeypatch: pytest.MonkeyPatch, variable: str | None
) -> None:
    if variable is not None:
        monkeypatch.setenv(VARIABLE, variable)
    snapshot_id = with_snapshot(default_data_root)

    completed = run(make_config(snapshot_id, LONG_AND_SHORT))

    assert completed.run_dir.parent == default_data_root / "runs"
    assert resolve_data_root() == ResolvedDataRoot(default_data_root, DataRootSource.DEFAULT)


def test_the_default_is_created_on_first_use(default_data_root: Path) -> None:
    assert not default_data_root.exists()

    resolved = resolve_data_root()

    assert resolved == ResolvedDataRoot(default_data_root, DataRootSource.DEFAULT)
    assert default_data_root.is_dir()


def test_run_creates_the_default_on_first_use(default_data_root: Path) -> None:
    # The new default holds no snapshot, so the run fails, but only after resolving it.
    with pytest.raises(SnapshotNotFoundError):
        run(make_config("0" * 64, LONG_AND_SHORT))
    assert default_data_root.is_dir()


def test_a_missing_argument_fails_fast(
    tmp_path: Path, variable_root: Path, default_data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "typo"
    variable_root.mkdir()
    monkeypatch.setenv(VARIABLE, str(variable_root))

    for attempt in (lambda: resolve_data_root(missing), lambda: run_with_root(missing)):
        with pytest.raises(RunError, match=r"typo \(argument\) does not exist"):
            attempt()

    assert not missing.exists()
    assert not default_data_root.exists()
    assert list(variable_root.iterdir()) == []


def test_a_missing_variable_fails_fast(
    tmp_path: Path, default_data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "typo"
    monkeypatch.setenv(VARIABLE, str(missing))

    for attempt in (resolve_data_root, lambda: run_with_root(None)):
        with pytest.raises(RunError, match=r"typo \(from WINDTUNNEL_DATA\) does not exist"):
            attempt()

    assert not missing.exists()
    assert not default_data_root.exists()


def run_with_root(data_root: Path | None) -> CompletedRun:
    return run(make_config("0" * 64, LONG_AND_SHORT), data_root=data_root)


@pytest.mark.parametrize("source", ["argument", "variable", "default"])
def test_the_start_log_line_names_the_data_root_and_its_source(
    source: str,
    argument_root: Path,
    variable_root: Path,
    default_data_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, data_root, expected = {
        "argument": (argument_root, argument_root, "argument"),
        "variable": (variable_root, None, "from WINDTUNNEL_DATA"),
        "default": (default_data_root, None, "default; WINDTUNNEL_DATA not set"),
    }[source]
    snapshot_id = with_snapshot(root)
    if source == "variable":
        monkeypatch.setenv(VARIABLE, str(variable_root))

    completed = run(make_config(snapshot_id, LONG_AND_SHORT), data_root=data_root)

    assert f"data root {root} ({expected})\n" in run_log_text(completed, root)


def test_the_public_layout_is_where_run_reads_and_writes(argument_root: Path) -> None:
    argument_root.mkdir()
    resolved = resolve_data_root(argument_root)
    assert resolved.snapshot_store == argument_root / "snapshots"
    assert resolved.runs_dir == argument_root / "runs"
    assert resolved.logs_dir == argument_root / "logs"
    assert resolved.download_cache == argument_root / "download_cache"

    resolved.snapshot_store.mkdir()
    bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
    snapshot_id = build_snapshot(resolved.snapshot_store, SESSIONS, bars)
    completed = run(make_config(snapshot_id, LONG_AND_SHORT), data_root=argument_root)

    assert completed.run_dir == resolved.runs_dir / completed.run_id
    [log] = resolved.logs_dir.iterdir()
    assert log.name.startswith(f"{completed.run_id}-")
