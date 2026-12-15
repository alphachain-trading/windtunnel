"""Isolates every test from the real data root (#86) and from the network (#68).

`WINDTUNNEL_DATA` is removed and the platform default (`platformdirs.user_data_path`)
points into the test's `tmp_path`, so no test reads or creates the real data root.

Tests marked `yfinance_live` download from Yahoo and run only with `--yfinance-live`.

The golden test records its comparison mode through `record_comparison_mode`, and the
terminal summary lists each golden run's mode, in the tolerance mode with the differing
provenance fields (#148).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import platformdirs
import pytest
from golden_run import ComparisonMode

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


COMPARISON_MODES = pytest.StashKey[dict[str, str]]()
SUMMARY_TITLE = "golden run comparison modes"

type ModeRecorder = Callable[[str, ComparisonMode, Sequence[str]], None]


@pytest.fixture
def record_comparison_mode(pytestconfig: pytest.Config) -> ModeRecorder:
    """Records a golden run's comparison mode, and in the tolerance mode the differing
    provenance fields, for the terminal summary (#148)."""

    def record(name: str, mode: ComparisonMode, fields: Sequence[str]) -> None:
        line = f"golden run {name}: {mode}" + (f" ({', '.join(fields)})" if fields else "")
        pytestconfig.stash.setdefault(COMPARISON_MODES, {})[name] = line

    return record


def pytest_terminal_summary(
    terminalreporter: pytest.TerminalReporter, config: pytest.Config
) -> None:
    lines = config.stash.get(COMPARISON_MODES, {})
    if lines:
        terminalreporter.write_sep("=", SUMMARY_TITLE)
        for line in lines.values():
            terminalreporter.write_line(line)
