"""Smoke test of the demos (#84): every script in `demos/` runs, twice in a row.

Each demo runs as a script in its own process, as from the command line, with a
temporary data root through `WINDTUNNEL_DATA` and a working directory outside the repo.
Running it as a script puts its directory on `sys.path`, which makes the demo's own
module importable for Run. A new demo is covered without test changes.

Demos use the normal data root (ADR 0002, Data root; #64). Its snapshot store must be
the same after both runs: a demo reuses its snapshot instead of building a new one on
every run. A demo that executes a run prints its run outcome: `new` on the first start
and `reproduced` on the second, a repeat run (ADR 0006, Repeat runs), with no second run
directory and no mismatch. A demo that only builds a snapshot is listed in
`SNAPSHOT_ONLY` and must not create a run result; every other demo must report both run
outcomes, so a new demo cannot pass without running.

A demo that needs data from the network has a preparation step (`PREPARATIONS`, by demo
name), run before its two runs. It builds the demo's own request in-process into a
scratch snapshot store, with `yfinance.Ticker` replaced by responses from
`tests/yfinance_responses.py`, which fills the demo's download cache in the test's
temporary data root. The demo runs then read only that cache. Demos without a
preparation step stay covered without test changes.

The preparation step returns the `instruments` table (with `fetched_at`) of its scratch
snapshot. After both runs the demo's snapshot must have an equal table: the demo read
the prepared cache entries instead of downloading, which would give new fetch times.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import ModuleType

import pyarrow as pa
import pytest
import yfinance  # type: ignore[import-untyped]  # no stubs or py.typed

from tests import yfinance_responses as yr
from windtunnel.importers import build_yfinance_snapshot
from windtunnel.run import resolve_data_root
from windtunnel.snapshot import read_snapshot

REPO_ROOT = Path(__file__).resolve().parents[1]
DEMOS = sorted(p for p in (REPO_ROOT / "demos").glob("*.py") if p.name != "__init__.py")


def _load(demo: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"_demo_{demo.stem}", demo)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _prepare_yfinance_snapshot(
    demo: Path, data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> pa.Table:
    """Fill the demo's download cache from fixture responses, through the real importer."""
    request = _load(demo).snapshot_request()
    # One price level per ticker, so the responses differ.
    bases = {ticker: 25.0 + 10.0 * n for n, ticker in enumerate(request.instruments)}

    class FixtureTicker:
        def __init__(self, ticker: str) -> None:
            self._ticker = ticker

        def history(self, *, start: str, end: str, **_: object) -> object:
            last = date.fromisoformat(end).toordinal() - 1
            dates = yr.sessions(date.fromisoformat(start), date.fromordinal(last))
            return yr.response(bases[self._ticker], dates)

    monkeypatch.setattr(yfinance, "Ticker", FixtureTicker)
    demo_root = resolve_data_root(data_root)
    scratch_store = data_root / "scratch-snapshots"
    scratch_store.mkdir()
    snapshot_id = build_yfinance_snapshot(scratch_store, demo_root.download_cache, request)
    return read_snapshot(scratch_store, snapshot_id).instruments


PREPARATIONS: dict[str, Callable[[Path, Path, pytest.MonkeyPatch], pa.Table]] = {
    "yfinance_snapshot": _prepare_yfinance_snapshot,
}

# Demos that build a snapshot and execute no run.
SNAPSHOT_ONLY = frozenset({"yfinance_snapshot"})


def test_demos_are_found() -> None:
    assert DEMOS


@pytest.mark.parametrize("demo", DEMOS, ids=lambda path: path.stem)
def test_a_demo_runs_twice_in_a_row(
    demo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_root = tmp_path / "data"
    data_root.mkdir()
    prepared = (
        PREPARATIONS[demo.stem](demo, data_root, monkeypatch) if demo.stem in PREPARATIONS else None
    )
    env = {**os.environ, "WINDTUNNEL_DATA": str(data_root)}
    snapshot_store = data_root / "snapshots"
    listings: list[list[str]] = []
    outputs: list[str] = []
    for attempt in (1, 2):
        result = subprocess.run(
            [sys.executable, str(demo)],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        assert result.returncode == 0, f"attempt {attempt}:\n{result.stdout}{result.stderr}"
        listings.append(sorted(p.name for p in snapshot_store.iterdir()))
        outputs.append(result.stdout)

    first, second = listings
    assert first, f"no snapshot in {snapshot_store}"
    assert second == first
    runs = data_root / "runs"
    if demo.stem in SNAPSHOT_ONLY:
        assert not runs.exists()
        assert all("run outcome:" not in output for output in outputs)
    else:
        assert "run outcome: new" in outputs[0].splitlines()
        assert "run outcome: reproduced" in outputs[1].splitlines()
        assert len([p for p in runs.iterdir() if not p.name.startswith(".")]) == 1
        assert not (runs / ".mismatch").exists()
    if prepared is not None:
        (snapshot_id,) = second
        assert read_snapshot(snapshot_store, snapshot_id).instruments == prepared
