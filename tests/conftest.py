"""Isolates every test from the real data root (#86) and from the network (#68).

`WINDTUNNEL_DATA` is removed and the platform default (`platformdirs.user_data_path`)
points into the test's `tmp_path`, so no test reads or creates the real data root.

Tests marked `yfinance_live` download from Yahoo and run only with `--yfinance-live`.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib
import platformdirs
import pytest

# Workaround until #186 is fixed, then remove: on a desktop `write_report` draws with TkAgg,
# whose objects are later freed on other threads, with errors and a hang of the test suite.
matplotlib.use("Agg")

LIVE_OPTION = "--yfinance-live"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        LIVE_OPTION,
        action="store_true",
        help="run the tests marked yfinance_live, which download from Yahoo",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption(LIVE_OPTION):
        return
    skip = pytest.mark.skip(reason=f"downloads from Yahoo; run with {LIVE_OPTION}")
    for item in items:
        if "yfinance_live" in item.keywords:
            item.add_marker(skip)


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
