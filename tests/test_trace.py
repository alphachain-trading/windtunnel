"""Trace records through Run (ADR 0005, Trace; ADR 0006, Trace records; #41).

`TracingStrategy` writes the kinds `decision` (in `decide`) and `refit` (in `refit`) with
every field type; its parameter `fault` breaks one record or its declaration. The sink
checks every record, selected or not (D3 on #41), and the declaration at component
construction, before the first step (D2 on #41).
"""

from __future__ import annotations

import importlib
import json
from dataclasses import asdict, fields, replace
from pathlib import Path

import golden_run as gr
import pyarrow as pa
import pytest

from tests.components.trace_strategy import DECLARATION_FAULTS, RECORD_FAULTS
from tests.schema_pins import arrow_columns, canonical_digest, pin_message
from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from tests.test_repeat_runs import files_of, nondeterministic_config
from tests.test_walking_skeleton import S1, S2, S3, S4, SESSIONS, make_config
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
    trace_kind_dir,
)
from windtunnel.persistence.trace_store import ARROW_TYPES, FRAMEWORK_COLUMNS
from windtunnel.run import OnExistingRun, RunError, load_run_config, run

STRATEGY_ID = "tracer"
ALL_KINDS = frozenset({"decision", "refit"})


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


@pytest.mark.parametrize("selection", [frozenset(), ALL_KINDS], ids=["unselected", "selected"])
@pytest.mark.parametrize("fault", sorted(RECORD_FAULTS))
def test_a_record_that_breaks_its_schema_fails_the_run(
    data_root: Path, snapshot_id: str, fault: str, selection: frozenset[str]
) -> None:
    kind = {"undeclared_kind": "other", "refit_bool_as_int": "refit"}.get(fault, "decision")
    with pytest.raises(DecisionPipelineError) as caught:
        run(tracing_config(snapshot_id, fault), data_root=data_root, trace=selection)
    message = str(caught.value)
    assert message.startswith(f"strategy '{STRATEGY_ID}', trace kind '{kind}', session {S2}: ")
    assert RECORD_FAULTS[fault] in message
    # The record of S1 passed, so the run reached S2; it stored nothing.
    log = run_log(data_root)
    assert f"session {S1}" in log
    # Positive control of the "orders placed" checks: the session line carries the summary.
    assert any(f"session {S1}: " in line and "orders placed" in line for line in log.splitlines())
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
    assert "orders placed" not in run_log(data_root)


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


# --- the run option and the repeat-run rules (ADR 0004, ADR 0006; D4, D10 on #41) ------

DECISION_ROWS = (
    {"session": S1, "intent_id": None, "seen": S1, "count": 1, "ratio": None, "flag": False,
     "label": None},
    {"session": S2, "intent_id": "i2", "seen": S2, "count": 2, "ratio": 0.5, "flag": True,
     "label": "d2"},
    {"session": S3, "intent_id": None, "seen": S3, "count": 3, "ratio": 0.75, "flag": False,
     "label": "d3"},
    {"session": S4, "intent_id": "i4", "seen": S4, "count": 4, "ratio": 1.0, "flag": True,
     "label": "d4"},
)  # fmt: skip
REFIT_ROWS = tuple(
    {"session": s, "intent_id": None, "refits": n} for n, s in enumerate((S1, S2, S3, S4), 1)
)


def logs(data_root: Path) -> list[Path]:
    directory = data_root / "logs"
    return sorted(directory.iterdir()) if directory.exists() else []


def test_the_selected_kinds_round_trip_through_the_reader(
    data_root: Path, snapshot_id: str
) -> None:
    completed = run(tracing_config(snapshot_id), data_root=data_root, trace=ALL_KINDS)

    decision = read_trace(completed.run_dir, STRATEGY_ID, "decision")
    refit = read_trace(completed.run_dir, STRATEGY_ID, "refit")
    assert decision.manifest == TraceManifest(1, "strategy", STRATEGY_ID, "decision")
    assert decision.columns == ("session", "intent_id", "seen", "count", "ratio", "flag", "label")
    assert decision.rows == DECISION_ROWS
    assert refit.manifest == TraceManifest(1, "strategy", STRATEGY_ID, "refit")
    assert refit.columns == ("session", "intent_id", "refits")
    assert refit.rows == REFIT_ROWS
    assert sorted(p.name for p in (completed.run_dir / "trace" / "strategy").iterdir()) == [
        STRATEGY_ID
    ]


def test_only_the_selected_kinds_are_stored_and_unselected_stored_kinds_stay(
    data_root: Path, snapshot_id: str
) -> None:
    config = tracing_config(snapshot_id)
    first = run(config, data_root=data_root, trace=frozenset({"decision"}))
    kinds = first.run_dir / "trace" / "strategy" / STRATEGY_ID
    assert sorted(p.name for p in kinds.iterdir()) == ["decision"]
    before = files_of(kinds / "decision")

    second = run(config, data_root=data_root, trace=frozenset({"refit"}))

    assert second.outcome is RunOutcome.REPRODUCED
    assert sorted(p.name for p in kinds.iterdir()) == ["decision", "refit"]
    assert files_of(kinds / "decision") == before
    assert read_trace(second.run_dir, STRATEGY_ID, "refit").rows == REFIT_ROWS


def test_an_equal_stored_kind_is_reused(data_root: Path, snapshot_id: str) -> None:
    config = tracing_config(snapshot_id)
    first = run(config, data_root=data_root, trace=ALL_KINDS)
    before = files_of(first.run_dir)

    second = run(config, data_root=data_root, trace=ALL_KINDS)

    assert second.outcome is RunOutcome.REPRODUCED
    assert files_of(first.run_dir) == before
    path = trace_kind_dir(first.run_dir, STRATEGY_ID, "decision")
    assert f"trace kind decision of strategy {STRATEGY_ID} reused, equal: {path}" in (
        logs(data_root)[-1].read_text(encoding="utf-8")
    )


def test_a_different_stored_kind_fails_the_run_and_stays(data_root: Path, snapshot_id: str) -> None:
    entry = StrategyEntry(
        id="flipper",
        component="tests.components.trace_strategy:FlipTraceStrategy",
        refit_schedule=RefitSchedule.NEVER,
        params={},
    )
    config = replace(make_config(snapshot_id, ()), strategies=(entry,))
    first = run(config, data_root=data_root, trace=frozenset({"flip"}))
    before = files_of(first.run_dir)

    with pytest.raises(PersistenceError) as caught:
        run(config, data_root=data_root, trace=frozenset({"flip"}))

    path = trace_kind_dir(first.run_dir, "flipper", "flip")
    assert str(caught.value) == (
        f"{path}: the stored trace kind 'flip' of strategy 'flipper' differs from the one of "
        "this run; it is never overwritten"
    )
    assert files_of(first.run_dir) == before


def test_no_trace_is_stored_after_a_fingerprint_mismatch(data_root: Path, snapshot_id: str) -> None:
    config = nondeterministic_config(snapshot_id)
    first = run(config, data_root=data_root)

    with pytest.raises(RunError, match="non-deterministic"):
        run(config, data_root=data_root, trace=frozenset({"flip"}))

    (mismatch_dir,) = (data_root / "runs" / ".mismatch").iterdir()
    assert not (first.run_dir / "trace").exists()
    assert not (mismatch_dir / "trace").exists()


def test_a_selected_kind_no_component_declares_fails_the_run(
    data_root: Path, snapshot_id: str
) -> None:
    with pytest.raises(RunError) as caught:
        run(
            tracing_config(snapshot_id),
            data_root=data_root,
            trace=frozenset({"decision", "nope"}),
        )
    message = str(caught.value)
    assert message == (
        "trace selects kinds no component of the run declares: nope; declared: decision, refit"
    )
    log = run_log(data_root)
    assert message in log
    assert "orders placed" not in log
    assert not (data_root / "runs").exists() or not any((data_root / "runs").iterdir())


@pytest.mark.parametrize("trace", ["decision", frozenset({1}), {"decision"}])
def test_a_trace_option_that_is_not_a_frozenset_of_str_is_refused_before_the_run_id(
    data_root: Path, snapshot_id: str, trace: object
) -> None:
    with pytest.raises(RunError, match=r"^trace must be a frozenset of str, got "):
        run(tracing_config(snapshot_id), data_root=data_root, trace=trace)  # type: ignore[arg-type]  # the fault
    assert logs(data_root) == []
    assert not (data_root / "runs").exists()


def test_skip_with_a_trace_selection_is_refused_before_the_run_id(
    data_root: Path, snapshot_id: str
) -> None:
    config = tracing_config(snapshot_id)
    first = run(config, data_root=data_root)
    before, logs_before = files_of(first.run_dir), logs(data_root)

    with pytest.raises(RunError) as caught:
        run(
            config,
            data_root=data_root,
            on_existing_run=OnExistingRun.SKIP,
            trace=frozenset({"decision"}),
        )

    assert str(caught.value) == (
        "trace ['decision'] with on_existing_run skip: skip does not run, so it cannot store "
        "trace records; use verify"
    )
    assert logs(data_root) == logs_before
    assert files_of(first.run_dir) == before
    # Positive control: skip without a selection runs to a log of its own.
    skipped = run(config, data_root=data_root, on_existing_run=OnExistingRun.SKIP)
    assert skipped.outcome is RunOutcome.SKIPPED
    assert len(logs(data_root)) == len(logs_before) + 1


# --- trace equivalence (ADR 0007, Trace equivalence; D7 on #41) -------------------------

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_NAMES = gr.golden_names(REPO_ROOT)


def declared_kinds(config: RunConfig) -> frozenset[str]:
    """Every trace kind the run config's components declare: its strategies' today."""
    kinds: set[str] = set()
    for entry in config.strategies:
        module, _, name = entry.component.partition(":")
        strategy_class = getattr(importlib.import_module(module), name)
        kinds |= set(strategy_class(strategy_class.normalize_params(entry.params)).trace_kinds)
    return frozenset(kinds)


def test_a_golden_run_config_declares_trace_kinds() -> None:
    # Positive control: the equivalence test below stores trace records for at least one
    # golden run config, so it compares runs with and without them.
    kinds = {
        n: declared_kinds(load_run_config(gr.GoldenFiles(REPO_ROOT, n).run_config))
        for n in GOLDEN_NAMES
    }
    assert kinds["stage1"] == {"decision"}
    assert kinds["stage2"] == {"fit", "levels", "signal", "z_threshold"}


@pytest.mark.parametrize("all_first", [False, True], ids=["none_first", "all_first"])
@pytest.mark.parametrize("name", GOLDEN_NAMES)
def test_the_result_does_not_depend_on_the_trace_selection(
    tmp_path: Path, name: str, all_first: bool
) -> None:
    files = gr.GoldenFiles(REPO_ROOT, name)
    config = load_run_config(files.run_config)
    gr.copy_files(files.snapshots / config.snapshot_id, tmp_path / "snapshots" / config.snapshot_id)
    kinds = declared_kinds(config)
    selections = (kinds, frozenset()) if all_first else (frozenset(), kinds)

    first, second = (
        run(config, data_root=tmp_path, log_file=False, trace=selection) for selection in selections
    )

    assert (first.outcome, second.outcome) == (RunOutcome.NEW, RunOutcome.REPRODUCED)
    assert second.run_dir == first.run_dir
    stored = {
        p.name
        for strategy in (first.run_dir / "trace" / "strategy").glob("*")
        for p in strategy.iterdir()
    }
    assert stored == kinds
