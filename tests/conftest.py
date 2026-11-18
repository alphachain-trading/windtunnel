"""Isolates every test from the real data root (#86).

`WINDTUNNEL_DATA` is removed and the platform default (`platformdirs.user_data_path`)
points into the test's `tmp_path`, so no test reads or creates the real data root.
"""

from __future__ import annotations

from pathlib import Path

import platformdirs
import pytest


@pytest.fixture
def default_data_root(tmp_path: Path) -> Path:
    """Where the patched platform default puts the data root; not created up front."""
    return tmp_path / "platform-user-data" / "windtunnel"


@pytest.fixture(autouse=True)
def isolate_data_root(monkeypatch: pytest.MonkeyPatch, default_data_root: Path) -> None:
    monkeypatch.delenv("WINDTUNNEL_DATA", raising=False)

    def user_data_path(appname: str | None = None, appauthor: object = None) -> Path:
        assert (appname, appauthor) == ("windtunnel", False)
        return default_data_root

    monkeypatch.setattr(platformdirs, "user_data_path", user_data_path)
