"""The QuantStats HTML report through `write_report` (#177; ADR 0006, Reports).

Every run uses the Scripted strategy, fill convention (0, close), EqualSize, PassThrough,
zero borrow and slippage, on bars with open = close. Tests R1-R3 and R6 work on a copy of
one shared run, R4 on the shared run itself, so `reports/` is absent before each write.
R7 runs its own ruin cases. No test opens a network connection. All tickers and prices
are invented.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import matplotlib
import pandas as pd
import pytest
import quantstats

from tests.cost_configs import commission
from tests.report_guards import (
    REPORT_WARNING_FILTERS,
    pdf_backend,  # noqa: F401  # a fixture, requested by name
    refuse_network,
)
from tests.synthetic_snapshots import build_snapshot
from tests.test_intent_book_feedback import S1, S2, S6, SESSIONS, bar
from tests.test_walking_skeleton import make_config, open_intent
from windtunnel.analysis import read_equity_curve
from windtunnel.kernel import (
    ComponentConfig,
    FillConvention,
    InitialCapital,
    Instrument,
    PriceField,
    RunConfig,
    RunOutcome,
    Session,
)
from windtunnel.persistence import read_run_result
from windtunnel.report import ReportError, write_report
from windtunnel.run import run

pytestmark = list(REPORT_WARNING_FILTERS)

AAA, BBB = Instrument("AAA"), Instrument("BBB")
EXTRA_MESSAGE = "windtunnel.report needs the extra: pip install 'windtunnel[report]'"
REPORTS = "reports"
REFUSAL = "the report refuses a run whose equity falls to or below zero"


@pytest.fixture(autouse=True, scope="module")
def no_network() -> Iterator[None]:
    """Any connection or name lookup fails for the whole module."""

    with pytest.MonkeyPatch.context() as patch:
        refuse_network(patch)
        yield


@dataclass(frozen=True, slots=True)
class HtmlCall:
    """One call of `quantstats.reports.html`: its arguments and the files in the output's
    directory, with their bytes and inodes, when it was called."""

    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    files_at_call: dict[str, tuple[bytes, int]]


@pytest.fixture
def html_calls(monkeypatch: pytest.MonkeyPatch) -> list[HtmlCall]:
    """A spy on `quantstats.reports.html`: records each call, then calls the original."""
    calls: list[HtmlCall] = []
    original: Callable[..., Any] = quantstats.reports.html

    def spy(*args: Any, **kwargs: Any) -> Any:
        directory = Path(kwargs["output"]).parent
        files = {p.name: (p.read_bytes(), p.stat().st_ino) for p in directory.iterdir()}
        calls.append(HtmlCall(args, kwargs, files))
        return original(*args, **kwargs)

    monkeypatch.setattr(quantstats.reports, "html", spy)
    return calls


def run_once(
    data_root: Path,
    closes: dict[str, tuple[float, ...]],
    schedule: tuple[Any, ...],
    *,
    capital: str,
    gross_notional: str,
    per_share: str,
    period_end: Session,
) -> tuple[RunConfig, Path]:
    """Run `schedule` on bars with open = close per session S0..S6; the config and the run
    directory of the new run."""
    bars = tuple(
        bar(name, session, price, price)
        for name, path in closes.items()
        for session, price in zip(SESSIONS, path, strict=True)
    )
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars)
    config = make_config(
        snapshot_id,
        schedule,
        instruments=tuple(Instrument(name) for name in closes),
        period_end=period_end,
        fill_convention=FillConvention(0, PriceField.CLOSE),
        initial_capital=InitialCapital(Decimal(capital), "USD"),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction:EqualSize",
            {"gross_notional": gross_notional},
        ),
        commission=commission(per_share=per_share, max_pct_of_trade_value="1"),
    )
    completed = run(config, data_root=data_root)
    assert completed.outcome is RunOutcome.NEW
    return config, completed.run_dir


@dataclass(frozen=True, slots=True)
class SharedRun:
    config: RunConfig
    data_root: Path
    run_dir: Path


@pytest.fixture(scope="module")
def shared(tmp_path_factory: pytest.TempPathFactory) -> SharedRun:
    """Capital 100000.00, N = 10, no costs: 1 AAA bought at close S1 10.00; AAA closes
    10.10 at S2. Equity S1 99990.00 + 10.00 = 100000.00, S2 100000.10: the return is
    0.10 / 100000.00 = 1E-6 exactly, while the float quotient of the equities is
    1.000000000139778e-06."""
    data_root = tmp_path_factory.mktemp("shared") / "data"
    config, run_dir = run_once(
        data_root,
        {"AAA": (10.0, 10.0, 10.1, 10.2, 10.0, 10.3, 10.3)},
        ({"session": S1, "intents": (open_intent("long", "AAA", 1.0),)},),
        capital="100000.00",
        gross_notional="10",
        per_share="0",
        period_end=S6,
    )
    return SharedRun(config, data_root, run_dir)


def copy_of(shared: SharedRun, tmp_path: Path) -> Path:
    """A copy of the shared run directory under the same run ID, without the `reports/`
    that R4 writes into it, so no test depends on the order of the others."""
    return Path(
        shutil.copytree(
            shared.run_dir,
            tmp_path / shared.run_dir.name,
            ignore=shutil.ignore_patterns(REPORTS),
        )
    )


# --- R1: the report is written in its place ----------------------------------------------


def test_the_report_is_written_under_reports(shared: SharedRun, tmp_path: Path) -> None:
    run_dir = copy_of(shared, tmp_path)
    assert not (run_dir / "reports").exists()
    path = write_report(run_dir)
    assert path == run_dir / "reports" / "quantstats.html"
    assert path.is_file()
    text = path.read_text("utf-8")
    assert "<!DOCTYPE html>" in text
    assert text.rstrip().endswith("</html>")


# --- R2, R3: what QuantStats receives ------------------------------------------------------


def test_no_benchmark_and_a_zero_risk_free_rate_are_passed_explicitly(
    shared: SharedRun, tmp_path: Path, html_calls: list[HtmlCall]
) -> None:
    run_dir = copy_of(shared, tmp_path)
    write_report(run_dir)
    (call,) = html_calls
    assert len(call.args) == 1
    assert "benchmark" in call.kwargs
    assert call.kwargs["benchmark"] is None
    assert "rf" in call.kwargs
    assert call.kwargs["rf"] == 0.0
    assert call.kwargs["title"] == f"Run {read_run_result(run_dir).run_id}"


def test_the_returns_are_the_artifact_returns_as_floats(
    shared: SharedRun, tmp_path: Path, html_calls: list[HtmlCall]
) -> None:
    run_dir = copy_of(shared, tmp_path)
    curve = read_equity_curve(run_dir)
    assert None not in [row.daily_return for row in curve]
    assert (curve[0].equity, curve[1].equity) == (
        Decimal("100000.000000"),
        Decimal("100000.100000"),
    )
    assert curve[1].daily_return == Decimal("0.000001000000")
    # The case discriminates: the float quotient of the equities differs from the float
    # of the artifact's return.
    assert float(curve[1].equity) / float(curve[0].equity) - 1 != 1e-06
    write_report(run_dir)
    (call,) = html_calls
    returns = call.args[0]
    assert isinstance(returns, pd.Series)
    assert list(returns.index) == [pd.Timestamp(row.session) for row in curve]
    assert returns.tolist() == [float(cast(Decimal, row.daily_return)) for row in curve]
    assert returns.tolist()[1] == 1e-06


# --- R4: the run result, the artifacts and a repeat run stay unchanged --------------------


def _digest(run_dir: Path, *, with_reports: bool) -> str:
    """SHA-256 over every path and file under `run_dir`, with or without `reports/`."""
    digest = hashlib.sha256()
    for path in sorted(run_dir.rglob("*")):
        relative = path.relative_to(run_dir)
        if not with_reports and relative.parts[0] == "reports":
            continue
        digest.update(relative.as_posix().encode() + b"\0")
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def test_the_report_leaves_the_run_result_and_its_artifacts_unchanged(
    shared: SharedRun,
) -> None:
    run_dir = shared.run_dir
    fingerprint = read_run_result(run_dir).fingerprint
    before = _digest(run_dir, with_reports=False)
    before_with_reports = _digest(run_dir, with_reports=True)
    write_report(run_dir)
    assert _digest(run_dir, with_reports=False) == before
    # Positive control: the same comparison over reports/ sees the report.
    assert _digest(run_dir, with_reports=True) != before_with_reports
    assert read_run_result(run_dir).fingerprint == fingerprint
    repeat = run(shared.config, data_root=shared.data_root)
    assert repeat.outcome is RunOutcome.REPRODUCED
    assert repeat.run_dir == run_dir


# --- R5: the missing extra -----------------------------------------------------------------


@pytest.mark.parametrize("package", ["pandas", "quantstats", "matplotlib"])
def test_without_the_extra_the_import_names_it(package: str) -> None:
    code = (
        "import sys\n"
        f"sys.modules[{package!r}] = None\n"
        "try:\n"
        "    import windtunnel.report\n"
        "except ImportError as exc:\n"
        "    print(f'{type(exc).__name__}: {exc}')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout == f"ImportError: {EXTRA_MESSAGE}\n"


# --- R6: writing again replaces the report through a temporary file ----------------------


def test_writing_again_replaces_the_report(
    shared: SharedRun, tmp_path: Path, html_calls: list[HtmlCall]
) -> None:
    run_dir = copy_of(shared, tmp_path)
    path = write_report(run_dir)
    first = (path.read_bytes(), path.stat().st_ino)
    assert write_report(run_dir) == path
    assert [p.name for p in (run_dir / "reports").iterdir()] == ["quantstats.html"]
    second_call = html_calls[1]
    output = Path(second_call.kwargs["output"])
    assert output.parent == run_dir / "reports"
    assert output.name.startswith(".tmp-")
    # While QuantStats writes, the previous report stays in place and readable.
    assert second_call.files_at_call == {"quantstats.html": first}
    assert path.stat().st_ino != first[1]


# --- R7: a run whose equity falls to or below zero is refused ----------------------------


def test_equity_below_zero_is_refused_at_its_session(
    tmp_path: Path, html_calls: list[HtmlCall]
) -> None:
    # The ruin case of #176: capital 1000.00, N = 1000, no costs: short 100 BBB at close
    # S1 10.00, cash 2000.00; BBB closes 25, 15, 20, 12, 12. Equity 2000.00 - 100 * close:
    # S1 1000.00 (0), S2 -500.00 (-1.5), S3 500.00 (null), S4 0.00 (-1), S5 800.00 (null),
    # S6 800.00 (0). The first refused session is S2.
    _config, run_dir = run_once(
        tmp_path / "data",
        {"BBB": (10.0, 10.0, 25.0, 15.0, 20.0, 12.0, 12.0)},
        ({"session": S1, "intents": (open_intent("short", "BBB", -1.0),)},),
        capital="1000.00",
        gross_notional="1000",
        per_share="0",
        period_end=S6,
    )
    with pytest.raises(ReportError) as refused:
        write_report(run_dir)
    assert str(refused.value) == f"{run_dir}: {REFUSAL}: session {S2}, equity -500.000000"
    assert html_calls == []
    assert not (run_dir / "reports").exists()


def test_equity_falling_to_zero_in_the_last_session_is_refused(
    tmp_path: Path, html_calls: list[HtmlCall]
) -> None:
    # The same short; BBB closes 20 at S2, the period end. Equity S1 1000.00 (0), S2
    # 2000.00 - 2000.00 = 0.00, return 0 / 1000.00 - 1 = -1. No return is null.
    _config, run_dir = run_once(
        tmp_path / "data",
        {"BBB": (10.0, 10.0, 20.0, 20.0, 20.0, 20.0, 20.0)},
        ({"session": S1, "intents": (open_intent("short", "BBB", -1.0),)},),
        capital="1000.00",
        gross_notional="1000",
        per_share="0",
        period_end=S2,
    )
    curve = read_equity_curve(run_dir)
    assert [row.daily_return for row in curve] == [Decimal("0E-12"), Decimal("-1.000000000000")]
    with pytest.raises(ReportError) as refused:
        write_report(run_dir)
    assert str(refused.value) == f"{run_dir}: {REFUSAL}: session {S2}, equity 0.000000"
    assert html_calls == []


def test_a_null_return_in_the_first_session_names_the_initial_capital(
    tmp_path: Path, html_calls: list[HtmlCall]
) -> None:
    # Capital 0.00 (accepted until #101), N = 10, 0.01 per share: 1 AAA bought at close
    # S1 10.00; cash -10.01, equity -0.01. The previous equity of S1 is the initial
    # capital 0.00, so the return of S1 is null. The run config stores the capital in its
    # canonical form, 0.
    _config, run_dir = run_once(
        tmp_path / "data",
        {"AAA": (10.0,) * 7},
        ({"session": S1, "intents": (open_intent("long", "AAA", 1.0),)},),
        capital="0.00",
        gross_notional="10",
        per_share="0.01",
        period_end=S2,
    )
    curve = read_equity_curve(run_dir)
    assert (curve[0].equity, curve[0].daily_return) == (Decimal("-0.010000"), None)
    with pytest.raises(ReportError) as refused:
        write_report(run_dir)
    assert str(refused.value) == f"{run_dir}: {REFUSAL}: session {S1}, initial capital 0"
    assert html_calls == []


# --- the matplotlib backend (#186) --------------------------------------------------------


def stub_html(monkeypatch: pytest.MonkeyPatch, *, fail: bool = False) -> list[str]:
    """Replace `quantstats.reports.html` by a stub that records the active matplotlib
    backend, then writes a minimal output file or, with `fail`, raises."""
    seen: list[str] = []

    def stub(*_args: Any, **kwargs: Any) -> None:
        seen.append(matplotlib.get_backend().lower())
        if fail:
            raise RuntimeError("QuantStats failed")
        Path(kwargs["output"]).write_text("<html></html>", "utf-8")

    monkeypatch.setattr(quantstats.reports, "html", stub)
    return seen


@pytest.mark.usefixtures("pdf_backend")
def test_the_report_is_drawn_with_agg_and_the_callers_matplotlib_backend_is_restored(
    shared: SharedRun, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = stub_html(monkeypatch)
    write_report(copy_of(shared, tmp_path))
    assert seen == ["agg"]
    assert matplotlib.get_backend().lower() == "pdf"


@pytest.mark.usefixtures("pdf_backend")
def test_the_callers_matplotlib_backend_is_restored_when_quantstats_raises(
    shared: SharedRun, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = stub_html(monkeypatch, fail=True)
    with pytest.raises(RuntimeError, match="QuantStats failed"):
        write_report(copy_of(shared, tmp_path))
    assert seen == ["agg"]
    assert matplotlib.get_backend().lower() == "pdf"


@pytest.mark.usefixtures("pdf_backend")
@pytest.mark.parametrize("fallback", [True, False])
@pytest.mark.parametrize("fail", [False, True])
def test_the_callers_backend_fallback_is_restored(
    shared: SharedRun,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fallback: bool,
    fail: bool,
) -> None:
    """D1 on #241: `matplotlib.use` sets `backend_fallback` to False; the caller's value
    holds afterwards, also when QuantStats raises."""
    matplotlib.rcParams["backend_fallback"] = fallback  # `pdf_backend` restores it
    stub_html(monkeypatch, fail=fail)
    if fail:
        with pytest.raises(RuntimeError, match="QuantStats failed"):
            write_report(copy_of(shared, tmp_path))
    else:
        write_report(copy_of(shared, tmp_path))
    assert matplotlib.rcParams["backend_fallback"] is fallback


# --- the caller's matplotlib state (#234) -------------------------------------------------

CALLER_STATE_SCRIPT = """
import datetime, socket, sys
from pathlib import Path
import matplotlib
import matplotlib.units as units
import numpy

def refuse(*_args, **_kwargs):
    raise OSError("network access in a test that forbids it")

socket.socket.connect = refuse
socket.getaddrinfo = refuse
if sys.argv[2] == "pyplot":
    import matplotlib.pyplot
matplotlib.rcParams["axes.grid"] = False
# The caller has chosen no backend: matplotlib's auto selection is still pending (#341).
assert matplotlib.get_backend(auto_select=False) is None, "a backend is chosen already"
# `dict.items` reads the raw values: `RcParams.items()` would resolve the auto backend, which
# imports pyplot and with it `matplotlib.dates`; that registers matplotlib's date converters
# and hides the case of a caller that has not (#341).
rc_before = dict(dict.items(matplotlib.rcParams))
units_before = dict(units.registry)

def check(when, rc_expected):
    rc_now = dict(dict.items(matplotlib.rcParams))
    assert rc_now == rc_expected, (when, [k for k in rc_expected if rc_expected[k] != rc_now[k]])
    for key, converter in units_before.items():
        assert units.registry[key] is converter, (when, key)
    for key, converter in units.registry.items():
        if key not in units_before:
            module = type(converter).__module__
            assert not module.startswith("pandas"), (when, key, module)
    if sys.argv[2] == "pyplot":
        assert set(units.registry) == set(units_before), (when, "registry keys")
    for key in (datetime.date, datetime.datetime, numpy.datetime64):
        module = type(units.registry.get(key)).__module__
        assert module.startswith("matplotlib.dates"), (when, key, module)

import windtunnel.report
check("import", rc_before)
report = windtunnel.report.write_report(Path(sys.argv[1]))
# `write_report` draws, so the backend matplotlib picks for the first plot is chosen and is
# active afterwards (D1 on #186); every other rcParam is the caller's.
check("write_report", {**rc_before, "backend": sys.argv[3]})
assert report.is_file()
print("ok")
"""


@pytest.mark.parametrize("before", ["pyplot", "matplotlib"])
def test_the_callers_rcparams_and_units_registry_are_the_same_after_import_and_report(
    shared: SharedRun, tmp_path: Path, before: str
) -> None:
    """T1 (D5, D9 on #234): in a fresh process, with and without pyplot imported first; the
    backend is still unchosen after the import (#341); after the report it is the one
    matplotlib picks (D1 on #186)."""
    run_dir = copy_of(shared, tmp_path)
    picked = subprocess.run(
        [sys.executable, "-c", "import matplotlib; print(matplotlib.get_backend())"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    result = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", CALLER_STATE_SCRIPT, str(run_dir), before, picked],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode, result.stdout) == (0, "ok\n"), result.stderr[-2000:]


CHOSEN_BACKEND_SCRIPT = """
import sys
from pathlib import Path
import matplotlib
matplotlib.use("pdf")
import quantstats
import windtunnel.report
seen = []

def stub(*_args, **kwargs):
    seen.append(matplotlib.get_backend().lower())
    Path(kwargs["output"]).write_text("<html></html>", "utf-8")

quantstats.reports.html = stub
windtunnel.report.write_report(Path(sys.argv[1]))
assert seen == ["agg"], seen
assert matplotlib.get_backend().lower() == "pdf", matplotlib.get_backend()
print("ok")
"""


def test_a_backend_the_caller_chose_before_the_import_is_not_part_of_the_report_style(
    shared: SharedRun, tmp_path: Path
) -> None:
    """#341: the style captured at import leaves out `backend`; a caller's `pdf` chosen
    before the import would otherwise be set again inside the style's `rc_context`, and the
    report would be drawn with it instead of Agg. In a fresh process, so the import is
    the first."""
    run_dir = copy_of(shared, tmp_path)
    result = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", CHOSEN_BACKEND_SCRIPT, str(run_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode, result.stdout) == (0, "ok\n"), result.stderr[-2000:]


def test_the_report_is_drawn_in_quantstats_style_not_the_callers(
    shared: SharedRun, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T2 (D5, D8 on #234): the stub sees QuantStats's `axes.grid` (True) although the
    caller set False; afterwards the caller's value holds."""
    seen: list[object] = []

    def stub(*_args: Any, **kwargs: Any) -> None:
        seen.append(matplotlib.rcParams["axes.grid"])
        Path(kwargs["output"]).write_text("<html></html>", "utf-8")

    monkeypatch.setattr(quantstats.reports, "html", stub)
    with matplotlib.rc_context({"axes.grid": False}):
        write_report(copy_of(shared, tmp_path))
        assert matplotlib.rcParams["axes.grid"] is False
    assert seen == [True]


FONT_LOGGER = "matplotlib.font_manager"
FINDFONT = "findfont: Font family 'Arial' not found."
OTHER = "another font message"


def logging_html(monkeypatch: pytest.MonkeyPatch, *, fail: bool = False) -> None:
    """Replace `quantstats.reports.html` by a stub that logs `FINDFONT` three times and
    `OTHER` once on matplotlib's font manager, then writes its output or, with `fail`,
    raises."""

    def stub(*_args: Any, **kwargs: Any) -> None:
        logger = logging.getLogger(FONT_LOGGER)
        for _ in range(3):
            logger.warning(FINDFONT)
        logger.warning(OTHER)
        if fail:
            raise RuntimeError("QuantStats failed")
        Path(kwargs["output"]).write_text("<html></html>", "utf-8")

    monkeypatch.setattr(quantstats.reports, "html", stub)


def font_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == FONT_LOGGER]


def test_each_findfont_message_is_logged_once_per_call_and_other_messages_pass(
    shared: SharedRun,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """T3 (D3, D5 on #234). Without the filter the stub's three repeats would all appear
    (six `findfont:` lines over two calls), which the assertion rejects."""
    logging_html(monkeypatch)
    filters_before = list(logging.getLogger(FONT_LOGGER).filters)
    with caplog.at_level(logging.WARNING, logger=FONT_LOGGER):
        write_report(copy_of(shared, tmp_path / "first"))
        write_report(copy_of(shared, tmp_path / "second"))
    assert font_lines(caplog) == [FINDFONT, OTHER, FINDFONT, OTHER]
    assert logging.getLogger(FONT_LOGGER).filters == filters_before


def test_the_findfont_filter_is_removed_when_quantstats_raises(
    shared: SharedRun,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    logging_html(monkeypatch, fail=True)
    filters_before = list(logging.getLogger(FONT_LOGGER).filters)
    with (
        caplog.at_level(logging.WARNING, logger=FONT_LOGGER),
        pytest.raises(RuntimeError, match="QuantStats failed"),
    ):
        write_report(copy_of(shared, tmp_path))
    assert font_lines(caplog) == [FINDFONT, OTHER]
    assert logging.getLogger(FONT_LOGGER).filters == filters_before
