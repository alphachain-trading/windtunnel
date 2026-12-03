"""Trace records through Run (ADR 0005, Trace; ADR 0006, Trace records; #41).

`TracingStrategy` writes the kinds `decision` (in `decide`) and `refit` (in `refit`) with
every field type; its parameter `fault` breaks one record or its declaration. The sink
checks every record, selected or not (D3 on #41), and the declaration at component
construction, before the first step (D2 on #41).
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from tests.components.trace_strategy import DECLARATION_FAULTS, RECORD_FAULTS
from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from tests.test_walking_skeleton import S1, S2, SESSIONS, make_config
from windtunnel.decision_pipeline import DecisionPipelineError
from windtunnel.kernel import RefitSchedule, RunConfig, RunOutcome, StrategyEntry
from windtunnel.run import run

STRATEGY_ID = "tracer"


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def snapshot_id(data_root: Path) -> str:
    bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
    return build_snapshot(data_root / "snapshots", SESSIONS, bars)


def tracing_config(snapshot_id: str, fault: str = "none") -> RunConfig:
    """`TracingStrategy` over S1 to S4, refitted at every session."""
    entry = StrategyEntry(
        id=STRATEGY_ID,
        component="tests.components.trace_strategy:TracingStrategy",
        refit_schedule=RefitSchedule.EVERY_SESSION,
        params={"fault": fault},
    )
    return replace(make_config(snapshot_id, ()), strategies=(entry,))


def run_log(data_root: Path) -> str:
    (log,) = (data_root / "logs").glob("*.log")
    return log.read_text(encoding="utf-8")


def test_a_run_whose_records_match_their_schemas_succeeds(
    data_root: Path, snapshot_id: str
) -> None:
    # The positive control of the fault tests: the same records, unbroken.
    completed = run(tracing_config(snapshot_id), data_root=data_root)
    assert completed.outcome is RunOutcome.NEW
    assert not (completed.run_dir / "trace").exists()


@pytest.mark.parametrize("fault", sorted(RECORD_FAULTS))
def test_a_record_that_breaks_its_schema_fails_the_run(
    data_root: Path, snapshot_id: str, fault: str
) -> None:
    kind = {"undeclared_kind": "other", "refit_bool_as_int": "refit"}.get(fault, "decision")
    with pytest.raises(DecisionPipelineError) as caught:
        run(tracing_config(snapshot_id, fault), data_root=data_root)
    message = str(caught.value)
    assert message.startswith(f"strategy '{STRATEGY_ID}', trace kind '{kind}', session {S2}: ")
    assert RECORD_FAULTS[fault] in message
    # The record of S1 passed, so the run reached S2; it stored nothing.
    assert f"session {S1}" in run_log(data_root)
    assert not (data_root / "runs").exists() or not any((data_root / "runs").iterdir())


@pytest.mark.parametrize("fault", sorted(DECLARATION_FAULTS))
def test_an_invalid_declaration_fails_the_run_before_the_first_step(
    data_root: Path, snapshot_id: str, fault: str
) -> None:
    with pytest.raises(DecisionPipelineError) as caught:
        run(tracing_config(snapshot_id, fault), data_root=data_root)
    message = str(caught.value)
    assert message.startswith(f"strategy '{STRATEGY_ID}' declares invalid trace kinds: ")
    assert repr(DECLARATION_FAULTS[fault]) in message
    assert ("reserved" in message) is fault.startswith("reserved")
    assert "session " not in run_log(data_root)
