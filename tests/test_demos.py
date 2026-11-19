"""Smoke test of the demos (#84): every script in `demos/` runs, twice in a row.

Each demo runs as a script in its own process, as from the command line, with a
temporary data root through `WINDTUNNEL_DATA` and a working directory outside the repo.
Running it as a script puts its directory on `sys.path`, which makes the demo's own
module importable for Run. A new demo is covered without test changes.

The snapshot store of the demo's data root (`<data root>/demo-data/<demo>/snapshots/`,
ADR 0002) must be the same after both runs: a demo reuses its snapshot instead of
building a new one on every run.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DEMOS = sorted(p for p in (REPO_ROOT / "demos").glob("*.py") if p.name != "__init__.py")


def test_demos_are_found() -> None:
    assert DEMOS


@pytest.mark.parametrize("demo", DEMOS, ids=lambda path: path.stem)
def test_a_demo_runs_twice_in_a_row(demo: Path, tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    data_root.mkdir()
    env = {**os.environ, "WINDTUNNEL_DATA": str(data_root)}
    snapshot_store = data_root / "demo-data" / demo.stem / "snapshots"
    listings: list[list[str]] = []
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

    first, second = listings
    assert first, f"no snapshot in {snapshot_store}"
    assert second == first
