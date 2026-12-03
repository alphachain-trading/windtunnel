"""Trace records through Run (ADR 0005, Trace; ADR 0006, Trace records; #41).

`TracingStrategy` writes the kinds `decision` (in `decide`) and `refit` (in `refit`) with
every field type; its parameter `fault` breaks one record or its declaration. The sink
checks every record, selected or not (D3 on #41), and the declaration at component
construction, before the first step (D2 on #41).
"""

from __future__ import annotations

import json
from dataclasses import asdict, fields, replace
from pathlib import Path

import pyarrow as pa
import pytest

from tests.components.trace_strategy import DECLARATION_FAULTS, RECORD_FAULTS
from tests.schema_pins import arrow_columns, canonical_digest, pin_message
from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from tests.test_walking_skeleton import S1, S2, SESSIONS, make_config
from windtunnel.decision_pipeline import DecisionPipelineError
from windtunnel.kernel import (
    RefitSchedule,
    RunConfig,
    RunOutcome,
    StrategyEntry,
    TraceFieldType,
    TraceSchema,
)
from windtunnel.persistence import (
    TRACE_SCHEMA_VERSION,
    PersistenceError,
    TraceManifest,
    read_trace,
    store_trace,
)
from windtunnel.persistence.trace_store import ARROW_TYPES, FRAMEWORK_COLUMNS, trace_kind_dir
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


# --- storage and reader (ADR 0006, Trace records; D5 on #41) ----------------------------

# Every field type, with a non-null and a null value.
REFERENCE_SCHEMA: TraceSchema = {
    "seen": TraceFieldType.SESSION,
    "count": TraceFieldType.INT,
    "ratio": TraceFieldType.FLOAT,
    "flag": TraceFieldType.BOOL,
    "label": TraceFieldType.STR,
}
REFERENCE_ROWS = (
    {"session": S1, "intent_id": None, "seen": S1, "count": -3, "ratio": 0.1, "flag": True,
     "label": "a"},
    {"session": S2, "intent_id": "x", "seen": None, "count": None, "ratio": None, "flag": None,
     "label": None},
    {"session": S1, "intent_id": "y", "seen": S2, "count": 2**63 - 1, "ratio": -1e300,
     "flag": False, "label": ""},
)  # fmt: skip


def trace_layout_digest() -> str:
    """SHA-256 of the declarative trace layout: path, framework columns, column types per
    field type, manifest keys."""
    return canonical_digest(
        {
            "path": str(trace_kind_dir(Path("<run dir>"), "<strategy ID>", "<kind>")),
            "framework_columns": arrow_columns(pa.schema(FRAMEWORK_COLUMNS)),
            "arrow_types": {str(t): str(a) for t, a in ARROW_TYPES.items()},
            "manifest_keys": sorted(f.name for f in fields(TraceManifest)),
        }
    )


def test_the_trace_layout_is_pinned_to_its_version(tmp_path: Path) -> None:
    store_trace(tmp_path, "s", "k", REFERENCE_SCHEMA, REFERENCE_ROWS)
    table = read_trace(tmp_path, "s", "k")

    assert table.columns == ("session", "intent_id", *REFERENCE_SCHEMA)
    assert table.rows == REFERENCE_ROWS
    stored = {"manifest": asdict(table.manifest), "columns": table.columns, "rows": table.rows}
    assert (TRACE_SCHEMA_VERSION, trace_layout_digest(), canonical_digest(stored)) == (
        1,
        "eb5bcc82dac80961273aed23b2ee21748de9f96c28f2fb0b051dcfc78714f782",
        "c09aaac172262c24c3eef8dc7e1237afdab76eca923c33898f6abbef8d3b187e",
    ), pin_message("trace layout", "TRACE_SCHEMA_VERSION", "ADR 0006, Trace records")


def test_the_reader_names_the_remedy_for_a_kind_that_is_not_stored(tmp_path: Path) -> None:
    store_trace(tmp_path, "s", "k", REFERENCE_SCHEMA, REFERENCE_ROWS)
    with pytest.raises(PersistenceError) as caught:
        read_trace(tmp_path, "s", "other")
    assert str(caught.value) == (
        f"{trace_kind_dir(tmp_path, 's', 'other')}: trace kind 'other' of strategy 's' is not "
        "stored; add it with a repeat run under on_existing_run 'verify' with 'other' in trace"
    )


def test_the_reader_refuses_another_trace_schema_version(tmp_path: Path) -> None:
    store_trace(tmp_path, "s", "k", REFERENCE_SCHEMA, REFERENCE_ROWS)
    manifest = trace_kind_dir(tmp_path, "s", "k") / "manifest.json"
    stored = json.loads(manifest.read_bytes())
    assert stored["trace_schema_version"] == TRACE_SCHEMA_VERSION  # positive control
    manifest.chmod(0o644)
    manifest.write_text(json.dumps({**stored, "trace_schema_version": 2}))
    with pytest.raises(PersistenceError, match=r"trace_schema_version 2, only 1 is read"):
        read_trace(tmp_path, "s", "k")
