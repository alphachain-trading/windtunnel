"""Logging for runs through Run (#83): the run log and console output.

The run log is `<data root>/logs/<run ID>-<started at>.log`; every line starts with the
run ID of the run that wrote it.
"""

from __future__ import annotations

import io
import logging
import shutil
import threading
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import tests.components.barrier_strategy as barrier_strategy
from tests.cost_configs import slippage
from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from tests.test_walking_skeleton import (
    LONG_AND_SHORT,
    S1,
    S2,
    S3,
    S4,
    SESSIONS,
    make_config,
    open_intent,
)
from windtunnel.kernel import ComponentConfig, RunConfigError
from windtunnel.persistence import read_run_result
from windtunnel.run import (
    CompletedRun,
    OnExistingRun,
    RunError,
    configure_console_logging,
    run,
)

LOGGER = logging.getLogger("windtunnel")


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def snapshot_id(data_root: Path) -> str:
    bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
    return build_snapshot(data_root / "snapshots", SESSIONS, bars)


@pytest.fixture(autouse=True)
def restore_windtunnel_logger() -> Iterator[None]:
    """Run sets the `windtunnel` logger level once; each test starts from a clean logger."""
    level, handlers = LOGGER.level, list(LOGGER.handlers)
    LOGGER.setLevel(logging.NOTSET)
    yield
    for handler in [h for h in LOGGER.handlers if h not in handlers]:
        LOGGER.removeHandler(handler)
        handler.close()
    LOGGER.setLevel(level)


def log_files(data_root: Path) -> list[Path]:
    logs = data_root / "logs"
    return sorted(logs.iterdir()) if logs.exists() else []


def file_handlers() -> list[logging.Handler]:
    return [h for h in LOGGER.handlers if isinstance(h, logging.FileHandler)]


def lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def test_the_run_log_is_written_by_default_and_holds_the_session_summaries(
    data_root: Path, snapshot_id: str
) -> None:
    completed = run(make_config(snapshot_id, LONG_AND_SHORT), data_root=data_root)

    [log] = log_files(data_root)
    assert log.name.startswith(f"{completed.run_id}-") and log.suffix == ".log"
    text = lines(log)
    assert all(line.startswith(f"{completed.run_id} ") for line in text)
    summaries = [line for line in text if " session 2026-" in line]
    # One summary per session of the period; two orders at S1, filled at S2.
    assert [s.split(" session ")[1].split(":")[0] for s in summaries] == [
        str(s) for s in (S1, S2, S3, S4)
    ]
    assert "2 orders placed, 0 fills" in summaries[0]
    assert "0 orders placed, 2 fills" in summaries[1]
    assert "2 positions" in summaries[1]
    # The fates of each session's decision join the same summary (D7 on #59).
    assert summaries[0].endswith("; fates passed 2, scaled 0, vetoed 0, rejected_unsizable 0")
    assert summaries[1].endswith("; fates passed 0, scaled 0, vetoed 0, rejected_unsizable 0")
    assert any("run started" in line for line in text)
    assert any("run result stored" in line for line in text)
    assert any("run finished" in line for line in text)


def test_the_run_log_is_kept_when_the_run_fails(data_root: Path, snapshot_id: str) -> None:
    # An intent outside the universe on the period end fails the run after S3.
    schedule = ({"session": S4, "intents": (open_intent("late", "CCC", 1.0),)},)
    with pytest.raises(RuntimeError, match="outside the universe"):
        run(make_config(snapshot_id, schedule), data_root=data_root)

    [log] = log_files(data_root)
    text = log.read_text(encoding="utf-8")
    assert "session 2026-03-05" in text
    assert "ERROR" in text and "run failed" in text and "outside the universe" in text


def test_the_run_log_is_kept_when_the_run_fails_at_run_start(
    data_root: Path, snapshot_id: str
) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT)
    run(config, data_root=data_root)
    with pytest.raises(RunError, match="already exists"):
        run(config, data_root=data_root, on_existing_run=OnExistingRun.FAIL)

    first, second = log_files(data_root)
    assert first.name != second.name
    failed = [p for p in (first, second) if "run failed" in p.read_text(encoding="utf-8")]
    assert len(failed) == 1
    assert "already exists" in failed[0].read_text(encoding="utf-8")
    assert "orders placed" not in failed[0].read_text(encoding="utf-8")


# An invalid run config yields no run: it fails before the run ID, with no run log and no
# run result; failures during a run go to the run log (decision 1 on the implementation
# plan of #62, replacing the rationale of decision 2 on #57). The failure during a run is
# `test_the_run_log_is_kept_when_the_run_fails` above.


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        pytest.param(
            {"slippage": slippage("-1")},
            r"invalid parameters for .*FixedBpsSlippage.*0 <= bps < 10000",
            id="bad-parameter",
        ),
        pytest.param(
            {"slippage": ComponentConfig("tests.components.one_share:OneShare", {})},
            r"component .*OneShare' lacks \['fill_price'\]",
            id="missing-interface-member",
        ),
        pytest.param(
            {"risk_manager": ComponentConfig("tests.components.nowhere:Missing", {})},
            r"cannot load component .*nowhere:Missing",
            id="unloadable-component",
        ),
    ],
)
def test_an_invalid_run_config_fails_before_the_run_id_without_run_log_or_run_result(
    data_root: Path, snapshot_id: str, changes: dict[str, Any], message: str
) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT, **changes)
    with pytest.raises(RunConfigError, match=message):
        run(config, data_root=data_root, log_file=True)

    assert log_files(data_root) == []
    assert not (data_root / "runs").exists() or list((data_root / "runs").iterdir()) == []


def test_a_failed_run_prints_no_traceback_on_the_console_and_keeps_it_in_the_run_log(
    data_root: Path, snapshot_id: str, capsys: pytest.CaptureFixture[str]
) -> None:
    # A caller's handler ahead of the console handler formats the record first and
    # caches its traceback text; the console must still omit it, the run log keep it.
    caller = logging.StreamHandler(io.StringIO())
    LOGGER.addHandler(caller)
    configure_console_logging()
    late = ({"session": S4, "intents": (open_intent("late", "CCC", 1.0),)},)
    with pytest.raises(RuntimeError, match="outside the universe"):
        run(make_config(snapshot_id, late), data_root=data_root)

    err = capsys.readouterr().err
    [failed] = [line for line in err.splitlines() if "run failed" in line]
    assert " ERROR windtunnel.run.runner: run failed: intent ('scripted', 'late') " in failed
    assert failed.endswith("has legs outside the universe: ['CCC']")
    assert "Traceback" not in err
    assert "Traceback" in caller.stream.getvalue()
    [log] = log_files(data_root)
    assert "Traceback" in log.read_text(encoding="utf-8")


def test_with_the_option_off_no_run_log_is_written(data_root: Path, snapshot_id: str) -> None:
    run(make_config(snapshot_id, LONG_AND_SHORT), data_root=data_root, log_file=False)
    assert log_files(data_root) == []


@pytest.mark.parametrize("outcome", ["success", "failure", "failure-at-run-start"])
def test_the_runs_handler_is_removed_after_the_run(
    data_root: Path, snapshot_id: str, outcome: str
) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT)
    if outcome == "failure":
        late = ({"session": S4, "intents": (open_intent("late", "CCC", 1.0),)},)
        config = make_config(snapshot_id, late)
    if outcome == "failure-at-run-start":
        run(config, data_root=data_root)
    handlers = list(LOGGER.handlers)

    if outcome == "success":
        run(config, data_root=data_root)
    else:
        with pytest.raises(RuntimeError):
            run(config, data_root=data_root, on_existing_run=OnExistingRun.FAIL)

    assert LOGGER.handlers == handlers
    assert file_handlers() == []


def test_two_concurrent_runs_each_log_only_their_own_records(
    data_root: Path, snapshot_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both runs wait for each other at every decision, so their records interleave; the
    # timeout fails the test on a bug instead of hanging the suite.
    monkeypatch.setattr(barrier_strategy, "BARRIER", threading.Barrier(2, timeout=30))
    configs = [
        make_config(snapshot_id, schedule)
        for schedule in (LONG_AND_SHORT, ({"session": S2, "intents": ()},))
    ]
    configs = [
        replace(
            c,
            strategies=(
                replace(
                    c.strategies[0],
                    component="tests.components.barrier_strategy:BarrierStrategy",
                ),
            ),
        )
        for c in configs
    ]
    results: dict[int, CompletedRun] = {}
    errors: list[BaseException] = []

    def target(index: int) -> None:
        try:
            results[index] = run(configs[index], data_root=data_root)
        except BaseException as error:
            errors.append(error)

    threads = [threading.Thread(target=target, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not any(t.is_alive() for t in threads)
    assert errors == []

    run_ids = {results[0].run_id, results[1].run_id}
    assert len(run_ids) == 2
    logs = log_files(data_root)
    assert len(logs) == 2
    for log in logs:
        run_id = log.name.split("-")[0]
        assert run_id in run_ids
        text = lines(log)
        assert sum(" session " in line for line in text) == 4
        assert all(line.startswith(f"{run_id} ") for line in text)


def test_the_run_result_is_identical_with_logging_on_and_off(
    data_root: Path, snapshot_id: str
) -> None:
    config = make_config(snapshot_id, LONG_AND_SHORT)
    with_log = run(config, data_root=data_root)
    saved = data_root / "saved"
    shutil.move(with_log.run_dir, saved)

    without_log = run(config, data_root=data_root, log_file=False)

    assert without_log.run_id == with_log.run_id
    assert read_run_result(without_log.run_dir) == read_run_result(saved)
    assert without_log.performance_metrics == with_log.performance_metrics


def test_console_lines_start_with_the_run_id(
    data_root: Path, snapshot_id: str, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_console_logging()
    completed = run(make_config(snapshot_id, LONG_AND_SHORT), data_root=data_root, log_file=False)
    logging.getLogger("windtunnel.example").info("outside a run")

    err = capsys.readouterr().err.splitlines()
    inside = [line for line in err if "outside a run" not in line]
    assert inside and all(line.startswith(f"{completed.run_id} ") for line in inside)
    assert any(line.startswith("- ") and "outside a run" in line for line in err)


def test_a_quieter_console_keeps_the_info_lines_in_the_run_log(
    data_root: Path, snapshot_id: str, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_console_logging(logging.WARNING)
    completed = run(make_config(snapshot_id, LONG_AND_SHORT), data_root=data_root)
    logging.getLogger("windtunnel.example").warning("console control")

    [log] = log_files(data_root)
    summaries = [line for line in lines(log) if " session 2026-" in line]
    assert [s.split(" session ")[1].split(":")[0] for s in summaries] == [
        str(s) for s in (S1, S2, S3, S4)
    ]
    assert all(f"{completed.run_id} " in s and " INFO " in s for s in summaries)
    err = capsys.readouterr().err.splitlines()
    assert [
        line for line in err if line.startswith(f"{completed.run_id} ") and " session 2026-" in line
    ] == []
    assert [
        line
        for line in err
        if line.startswith("- ") and line.endswith(" WARNING windtunnel.example: console control")
    ]


def test_a_debug_console_prints_debug_lines_outside_a_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_console_logging(logging.DEBUG)
    logging.getLogger("windtunnel.example").debug("debug outside a run")
    err = capsys.readouterr().err.splitlines()
    assert [
        line
        for line in err
        if line.startswith("- ") and line.endswith(" DEBUG windtunnel.example: debug outside a run")
    ]


def test_an_explicit_logger_level_is_respected_by_the_console_and_the_run_log(
    data_root: Path, snapshot_id: str, capsys: pytest.CaptureFixture[str]
) -> None:
    LOGGER.setLevel(logging.WARNING)
    configure_console_logging(logging.INFO)
    run(make_config(snapshot_id, LONG_AND_SHORT), data_root=data_root)
    logging.getLogger("windtunnel.example").info("info outside a run")

    [log] = log_files(data_root)
    assert [line for line in lines(log) if " session 2026-" in line] == []
    err = capsys.readouterr().err.splitlines()
    assert [
        line for line in err if line.endswith(" INFO windtunnel.example: info outside a run")
    ] == []

    # Positive control: with the logger level unset, the same console line is printed.
    LOGGER.setLevel(logging.NOTSET)
    configure_console_logging(logging.INFO)
    logging.getLogger("windtunnel.example").info("info outside a run")
    err = capsys.readouterr().err.splitlines()
    assert [line for line in err if line.endswith(" INFO windtunnel.example: info outside a run")]


def test_a_quieter_console_still_passes_info_lines_to_a_callers_root_handler() -> None:
    stream = io.StringIO()
    caller = logging.StreamHandler(stream)
    caller.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(caller)
    try:
        configure_console_logging(logging.WARNING)
        logging.getLogger("windtunnel.example").info("info outside a run")
    finally:
        root.removeHandler(caller)
    assert stream.getvalue().splitlines() == ["INFO windtunnel.example: info outside a run"]
